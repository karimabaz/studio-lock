"""Phone link's listener: who gets in, how they prove who they are, and the answer to a phone that looks for this computer.

It opens nothing while Phone link is off, and only answers: it never calls anyone. An address that isn't on the person's own
networks is closed before a byte is read. Every connection is TLS with a key that only that phone and this computer have
(PHONE-LINK.md, "TLS"), so it needs Python 3.13.
"""
import collections
import contextlib
import hmac
import os
import secrets
import select
import socket
import ssl
import struct
import threading
import time

from . import phone_network, phone_session, phone_state, store

EVERYWHERE = ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::"))
CIPHERS = "ECDHE-PSK-CHACHA20-POLY1305"                 # for TLS 1.2; TLS 1.3 has its own
HANDSHAKE_SECONDS = 3
MOST_ARRIVING, MOST_ARRIVING_EACH = 32, 8               # connections still in their handshake: in all, from one address
MOST_VISITING, MOST_VISITING_EACH = 8, 4                # and past it
FAILURES, REFUSED_SECONDS = 10, 60                      # so many failed handshakes in this time, then refused this long
PROBES_EACH, PROBES_CHECKED, PROBES_ANSWERED, PROBE_SECONDS = 5, 500, 50, 10
REMEMBERED = 1024                                       # addresses, probes: never more than this of each
NETWORKS_SECONDS = 60                                   # Tailscale may start or stop


def why_not():
    """Why this Python can't run Phone link, in a sentence, or None when it can."""
    try:
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).set_ciphers(CIPHERS)
        if ssl.HAS_PSK:
            return None
    except (AttributeError, ssl.SSLError):              # an older Python, or an OpenSSL without it
        pass
    return "Phone link needs Python 3.13 or newer, with TLS-PSK. Everything else in Studio Lock works on this one"


class Caller:
    """One connection. `named`: it said who it is; `known`: that is a paired phone or the open code; `phone_id`: which phone,
    once it proved it."""

    def __init__(self, connection, address):
        self.connection, self.address, self.since = connection, phone_network.household(address), time.monotonic()
        self.named = self.phone_id = self.leave_by = None
        self.known = self.visiting = False


class Door:
    """Who may come in, so that nobody keeps the person's phone out: a full doorway makes room, and an address whose handshakes
    keep failing waits a minute."""

    def __init__(self):
        self.lock, self.callers = threading.Lock(), []
        self._failures, self._refused_until, self._phones_at = {}, {}, {}

    def let_in(self, caller):
        """Take a new connection in, or not when its address has to wait. Returns (in or not, who has to go for it)."""
        with self.lock:
            if self._refused_until.get(caller.address, 0) > time.monotonic() and not self._is_shared(caller.address):
                return False, None
            arriving = [one for one in self.callers if not one.visiting]
            from_there = collections.Counter(one.address for one in arriving)
            self.callers.append(caller)
            if from_there[caller.address] >= MOST_ARRIVING_EACH:
                arriving = [one for one in arriving if one.address == caller.address]
            elif len(arriving) < MOST_ARRIVING:
                return True, None
            return True, min(arriving, key=lambda one: (bool(one.named) + one.known, -from_there[one.address], one.since))

    def settle(self, caller, phone_id):
        """The handshake is done. False when it was told to go meanwhile, or there are enough connections already."""
        with self.lock:
            visiting = [one.address for one in self.callers if one.visiting]
            if caller not in self.callers or len(visiting) >= MOST_VISITING or \
                    visiting.count(caller.address) >= MOST_VISITING_EACH:
                return False
            caller.visiting, caller.phone_id = True, phone_id
            if phone_id:
                self._phones_at.setdefault(caller.address, set()).add(phone_id)
                _keep_newest(self._phones_at)
            return True

    def send_away(self, caller):
        """End a connection now, wherever it is. The thread that serves it closes it."""
        with self.lock:
            if caller in self.callers:
                self.callers.remove(caller)
        try:
            socket.socket.shutdown(caller.connection, socket.SHUT_RDWR)     # not TLS's own: its thread may be using that
        except OSError:
            pass

    def failed(self, caller):
        """A handshake that named someone and failed. One that was told to go, or never said who it was, is no failure: a
        phone that a crowd pushes out is never refused for it."""
        with self.lock:
            if not caller.named or caller not in self.callers:
                return
            now = time.monotonic()
            who = (caller.address, caller.named) if self._is_shared(caller.address) else caller.address
            lately = [when for when in self._failures.pop(who, []) if now - when < REFUSED_SECONDS] + [now]
            self._failures[who] = lately[-FAILURES:]
            if len(lately) >= FAILURES:
                self._refused_until.pop(who, None)
                self._refused_until[who] = now + REFUSED_SECONDS
            _keep_newest(self._failures)
            _keep_newest(self._refused_until)

    def is_refused(self, caller, name):
        """Does this name have to wait, at an address that several phones share?"""
        return self._refused_until.get((caller.address, name), 0) > time.monotonic()

    def _is_shared(self, address):
        """Several paired phones came from here (a VPN or router that passes them on): then a failure counts against the name
        that was given, not against the address."""
        return len(self._phones_at.get(address, ())) > 1


def _keep_newest(remembered):
    while len(remembered) > REMEMBERED:
        del remembered[next(iter(remembered))]


class Host:
    """Answers phones for as long as the program that runs it does. Whichever program has the port answers; the others try
    again every second. It acts on every change of Phone link's state within a second."""

    def __init__(self):
        self.ended, self.report, self.door = threading.Event(), phone_session.Report(), Door()
        self.port, self._listening, self._finder = None, [], Finder()
        self._looking, self._state, self._keys, self._files = threading.Lock(), None, {}, None
        self._networks, self._networks_at = [], None
        self._nobody, self._told = secrets.token_bytes(32), set()
        self._thread = threading.Thread(target=self._run, name="phone-link", daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        """Stop answering. Phones aren't told anything: they connect again when something answers."""
        self.ended.set()
        self._thread.join(5)
        self._stop_listening()
        for caller in list(self.door.callers):
            self.door.send_away(caller)

    def is_listening(self):
        return bool(self._listening)

    def has_visitors(self):
        """Is a paired phone connected now?"""
        return any(caller.phone_id for caller in list(self.door.callers))

    def knows(self, phone_id):
        """Is this phone still paired, and Phone link on?"""
        return phone_state.PHONE + phone_id in self._keys

    # ------------------------------------------------------------ the state

    def _look(self):
        """Read Phone link's state again when its files changed, and the networks once a minute."""
        with self._looking:
            files = [_mark(phone_state.file_path(name)) for name in ("phones.json", "person.key")]
            if files != self._files or self._state["pairing"] and phone_state.is_over(self._state["pairing"]):
                self._state = phone_state.load()
                self._keys, self._files = phone_state.keys(self._state), files
            if self._networks_at is None or time.monotonic() - self._networks_at > NETWORKS_SECONDS:
                self._networks, self._networks_at = phone_network.own_networks(), time.monotonic()

    def _tidy(self):
        """Once a second: listen while Phone link is on and only then, and see out who may not stay. A forgotten phone has 2
        seconds to hear why."""
        self._look()
        port = self._state["port"] if self._keys else None
        if self._listening and self.port != port:
            self._stop_listening()
        if port and not self._listening:
            self._listen(port)
        for caller in list(self.door.callers):
            if port and (not caller.phone_id or self.knows(caller.phone_id)):
                caller.leave_by = None
            elif caller.leave_by is None:
                caller.leave_by = time.monotonic() + 2
            elif time.monotonic() > caller.leave_by:
                self.door.send_away(caller)

    # ------------------------------------------------------------ listening

    def _listen(self, port):
        opened = [found for kind, address in EVERYWHERE for way in (socket.SOCK_STREAM, socket.SOCK_DGRAM)
                  for found in [_open(kind, way, address, port)] if found]
        self._listening, self.port = opened, port
        if not any(one.type == socket.SOCK_STREAM for one in opened):       # another program has the port
            self._stop_listening()

    def _stop_listening(self):
        for one in self._listening:
            one.close()
        self._listening, self.port = [], None

    def _run(self):
        tidied = None
        while not self.ended.is_set():
            if tidied is None or time.monotonic() - tidied >= 1:
                self._try("look", self._tidy)
                tidied = time.monotonic()
            if not self._listening:
                self.ended.wait(0.5)
                continue
            for one in select.select(self._listening, [], [], 0.5)[0]:
                self._try("arrival", self._welcome if one.type == socket.SOCK_STREAM else self._answer_probe, one)

    def _try(self, what, act, *given):
        """Do it. Trouble there never ends Phone link; each kind is written down once."""
        try:
            act(*given)
        except Exception as error:
            if (what, type(error)) not in self._told:
                self._told.add((what, type(error)))
                store.add_history("phone_trouble", what=what, why="%s: %s" % (type(error).__name__, error))

    def _answer_probe(self, listening):
        self._finder.answer(listening, self._networks, self._keys, self.port)

    # ------------------------------------------------------------ one connection

    def _welcome(self, listening):
        connection, address = listening.accept()
        caller = Caller(connection, address[0])
        welcome, leaves = self.door.let_in(caller) if phone_network.is_own(address[0], self._networks) else (False, None)
        if not welcome:
            connection.close()                          # before a byte is read or written
            return
        if leaves:
            self.door.send_away(leaves)
        threading.Thread(target=self._serve, args=(caller,), daemon=True).start()

    def _serve(self, caller):
        try:
            if self._shake_hands(caller):
                self._try("visit", self._talk, caller)
        finally:
            self.door.send_away(caller)
            caller.connection.close()

    def _shake_hands(self, caller):
        """The TLS handshake, in 3 seconds at most. Returns whether the caller proved who it is and may stay."""
        try:
            caller.connection.settimeout(HANDSHAKE_SECONDS)
            caller.connection = self._tls(caller).wrap_socket(caller.connection, server_side=True,
                                                              do_handshake_on_connect=False)
            if caller not in self.door.callers:         # told to go in that moment
                return False
            caller.connection.do_handshake()
        except (OSError, ValueError):
            self.door.failed(caller)
            return False
        is_phone = caller.named.startswith(phone_state.PHONE)
        return caller.known and self.door.settle(caller, caller.named[len(phone_state.PHONE):] if is_phone else None)

    def _tls(self, caller):
        """TLS as PHONE-LINK.md has it: a key of the caller's own and always a fresh key exchange with it, no certificates and
        no way to come back without the key."""
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.set_ciphers(CIPHERS)
        tls.options |= ssl.OP_NO_TICKET | ssl.OP_NO_COMPRESSION | ssl.OP_NO_RENEGOTIATION
        tls.options &= ~0x400                           # SSL_OP_ALLOW_NO_DHE_KEX: TLS 1.3 with the key alone
        tls.num_tickets = 0
        tls.set_psk_server_callback(lambda name: self._key_for(caller, name))
        return tls

    def _key_for(self, caller, name):
        """The key of whoever this name belongs to. A stranger gets one nobody has, so it fails exactly as a wrong key does."""
        caller.named, key = name or "nobody", None
        try:
            self._look()                                # a code opened, or a phone forgotten, a moment ago counts now
            key = None if self.door.is_refused(caller, name) else self._keys.get(name)
            code = self._state["pairing"]
            if key and name.startswith(phone_state.CODE) and time.time() >= code["expires"]:
                key = None
        except Exception as error:
            self._told.add(("look", type(error)))
        caller.known = bool(key)
        return key or hmac.new(self._nobody, caller.named.encode("utf-8", "replace"), "sha256").digest()

    def _talk(self, caller):
        """The connection's messages, until either side ends it."""
        line = phone_session.Line(caller.connection, lambda: not self.ended.is_set())
        phone = next((one for one in self._state["devices"] if one["id"] == caller.phone_id), None)
        with contextlib.suppress(OSError):              # the phone went
            if not caller.phone_id:
                phone_session.pair(self, line, caller.named[len(phone_state.CODE):])
            elif phone and self.knows(phone["id"]):     # else it was forgotten during the handshake
                phone_session.Visit(self, line, phone).run()


def _mark(file_path):
    """What changes about a file whenever it is written; None when it isn't there."""
    try:
        info = os.lstat(file_path)
        return info.st_ino, info.st_mtime_ns, info.st_size
    except OSError:
        return None


def _open(kind, way, address, port):
    """A socket that listens there, on a port no other program shares; None when it can't be had."""
    try:
        opened = socket.socket(kind, way)
    except OSError:
        return None
    try:
        if os.name == "nt":
            opened.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif way == socket.SOCK_STREAM:
            opened.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if kind == socket.AF_INET6:
            opened.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        opened.bind((address, port))
        if way == socket.SOCK_STREAM:
            opened.listen(64)
        opened.setblocking(False)
        return opened
    except OSError:
        opened.close()
        return None


class Finder:
    """Answers a paired phone that looks for this computer on the home network (PHONE-LINK.md, "Finding the computer"), and is
    silent to anyone else."""

    def __init__(self):
        self._asked, self._checked, self._answered, self._used = {}, [], [], {}

    def answer(self, listening, networks, keys, port):
        """Read one probe and answer it if it proves a paired phone's key, for the first time and within the limits."""
        try:
            probe, address = listening.recvfrom(256)
        except OSError:                                 # Windows: too long, or an earlier answer found nobody
            return
        nonce, proof = probe[4:20], probe[20:]
        if len(probe) != 52 or probe[:4] != b"SLD1" or not phone_network.is_own(address[0], networks) or \
                nonce in self._used or not self._may_check(address[0]):
            return
        for finder in (phone_state.finder_key(key) for name, key in keys.items() if name.startswith(phone_state.PHONE)):
            if hmac.compare_digest(_proof(finder, b"probe" + nonce), proof):
                if _count(self._answered, PROBES_ANSWERED):
                    self._used[nonce] = True
                    _keep_newest(self._used)
                    said = struct.pack(">H", port)
                    listening.sendto(b"SLR1" + said + _proof(finder, b"answer" + nonce + said), address)
                return

    def _may_check(self, address):
        lately = self._asked.pop(address, [])
        self._asked[address] = lately
        _keep_newest(self._asked)
        return _count(lately, PROBES_EACH) and _count(self._checked, PROBES_CHECKED)


def _proof(key, said):
    return hmac.new(key, said, "sha256").digest()


def _count(times, most):
    """Is there room for one more in the last 10 seconds? Then it is counted."""
    now = time.monotonic()
    times[:] = [when for when in times if now - when < PROBE_SECONDS]
    if len(times) < most:
        times.append(now)
        return True
    return False
