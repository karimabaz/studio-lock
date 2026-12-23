"""What a phone and this computer say to each other inside TLS: one JSON object a line, the phone asks and this answers
(PHONE-LINK.md, "Who the phone is", "Pairing" and "Messages"). A phone reads the report, asks for less and moves a waiting
job; nothing here gives agents more room.
"""
import hashlib
import json
import os
import socket
import threading
import time

from . import __version__, board, jobs, person, phone_state, report, store, turns

PROTOCOL = 2
PAIR_SECONDS, IDLE_SECONDS, WATCH_SECONDS, SEND_SECONDS = 30, 120, 30, 10
LONGEST_PROOF, LONGEST_REQUEST, LONGEST_ANSWER = 1024, 16 * 1024, 1024 * 1024
AT_ONCE, A_SECOND = 20, 1.0     # requests: this many at once, then so many a second
REPORT_SECONDS = 2.0
OPS = ("hello", "ping", "report", "watch", "mode", "reorder")


class Report:
    """The report as phones see it, made at most every 2 seconds for all of them together."""

    def __init__(self):
        self._lock, self._made, self._now = threading.Lock(), 0.0, None

    def now(self):
        """(etag, report). The etag stays the same until something changes besides the time and what is used right now."""
        with self._lock:
            if self._now is None or time.monotonic() - self._made >= REPORT_SECONDS:
                document = _without_secrets(report.document())
                lasting = dict(document, time=None, live=None, graphics=None,
                               running=[dict(job, memory_now_gb=None) for job in document["running"]],
                               waiting=[dict(job, why=jobs.in_words(job["why"] or "")) for job in document["waiting"]])
                etag = hashlib.sha256(json.dumps(lasting, sort_keys=True).encode()).hexdigest()[:16]
                self._now, self._made = (etag, document), time.monotonic()
            return self._now

    def forget(self):
        """Something changed just now: the next one is made anew."""
        with self._lock:
            self._now = None


def _without_secrets(value):
    """The same document with nothing in it that looks like a secret, whoever wrote it on the board."""
    if isinstance(value, dict):
        return {_without_secrets(name): _without_secrets(one) for name, one in value.items()}
    if isinstance(value, list):
        return [_without_secrets(one) for one in value]
    return store.clean_name(value, 1000) if isinstance(value, str) and value.strip() else value


class Line:
    """A phone's connection as lines of JSON. `still()` tells whether it may go on."""

    def __init__(self, stream, still):
        self._stream, self._still, self._kept = stream, still, b""

    def first(self, until):
        """The first line, in which the phone says who it is: None when it is too long or can't be read, WAITING when none
        came by then."""
        while b"\n" not in self._kept and len(self._kept) <= LONGEST_PROOF:
            more = self._receive()
            if more == b"" or time.monotonic() > until:
                return WAITING
            self._kept += more or b""
        line, _, self._kept = self._kept.partition(b"\n")
        return _parsed(line) if len(line) <= LONGEST_PROOF else None

    def requests(self, until):
        """Each request as it comes (None for one that can't be read), and now and then WAITING, so that whoever asks can
        look around. Ends when the phone goes, at `until()`, or after a request that is too long."""
        while True:
            line, found, rest = self._kept.partition(b"\n")
            if len(line) > LONGEST_REQUEST:
                return self.send(refusal(None, "too_large", "a request is at most 16 KB"))
            if found:
                self._kept = rest
                yield _parsed(line)
                continue
            if time.monotonic() > until() or not self._still():
                return
            more = self._receive()
            if more == b"":
                return
            self._kept += more or b""
            yield WAITING

    def _receive(self):
        """What came in the next half second: None when nothing did, b"" when the phone is gone."""
        self._stream.settimeout(0.5)
        try:
            return self._stream.recv(4096)
        except socket.timeout:
            return None
        except OSError:
            return b""

    def send(self, answer):
        self._stream.settimeout(SEND_SECONDS)
        self._stream.sendall(packed(answer))


WAITING = object()


def _parsed(line):
    try:
        return json.loads(line.decode())
    except (ValueError, RecursionError):
        return None


def _id_of(request):
    """The request's own id, given back only when it is a short text or a sane whole number."""
    number = request.get("id") if isinstance(request, dict) else None
    if isinstance(number, str) and len(number) <= 64 or type(number) is int and abs(number) <= 2 ** 53:
        return number
    return None


def answer(number, **more):
    return dict({"v": PROTOCOL, "id": number, "ok": True}, **more)


def refusal(number, code, message, **more):
    return dict({"v": PROTOCOL, "id": number, "ok": False, "error": code, "message": message}, **more)


def packed(said):
    """An answer as its line, never over 1 MiB: a report that would be longer has its longest lists cut in half, again and
    again, and says which in "cut"."""
    line = _line(said)
    document = dict(said["report"], cut=[]) if isinstance(said.get("report"), dict) else {}
    while len(line) > LONGEST_ANSWER:
        lists = {name: len(_line(one)) for name, one in document.items() if isinstance(one, list) and one and name != "cut"}
        if not lists:
            return _line(refusal(said["id"], "too_large", "this answer is over 1 MB"))
        longest = max(lists, key=lists.get)
        document[longest] = document[longest][:len(document[longest]) // 2]
        document["cut"] = sorted(set(document["cut"]) | {longest})
        line = _line(dict(said, report=document))
    return line


def _line(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode()


# ---------------------------------------------------------------- who it is

def proof(request):
    """(who a phone says it is, the key it gives for it) in its first line; both empty when that is something else."""
    said = request if isinstance(request, dict) and request.get("op") == "auth" else {}
    who, key = [one if isinstance(one, str) else "" for one in (said.get("who"), said.get("key"))]
    return who, key.encode("utf-8", "replace")


def welcome(request):
    """The answer to a phone that proved who it is."""
    return answer(_id_of(request))


def not_known(request):
    """The answer to anyone else, the same whatever was wrong."""
    return refusal(_id_of(request), "not_known", "this computer doesn't know this phone or code")


# ---------------------------------------------------------------- pairing

def pair(host, line, request, code_id):
    """The visit of whoever proved the one-time code. The first gets a key of its own; any later one hears that the code
    was used, because it may be the person's own phone and something else was quicker."""
    state = phone_state.use_code(code_id)
    if state == "used":
        line.send(refusal(_id_of(request), "code_used",
                          "This code was already used by another device; check the Studio Lock window"))
    if state != "ok":
        return
    line.send(welcome(request))
    until = time.monotonic() + PAIR_SECONDS
    for request in line.requests(lambda: until):
        if request is WAITING:
            continue
        number, op = _id_of(request), request.get("op") if isinstance(request, dict) else None
        if op == "hello":
            line.send(_greeting(number, None, ("hello", "pair")))
            continue
        line.send(_paired(host, number, code_id, request.get("name")) if op == "pair" else
                  refusal(number, "not_paired", "send pair first"))
        return


def _paired(host, number, code_id, name):
    phone = phone_state.add_phone(code_id, name)
    if not phone:
        return refusal(number, "too_many_phones", "Phone link is off, or %d phones are paired: forget one first" %
                       phone_state.MOST_PHONES)
    return answer(number, device={"id": phone["id"], "name": phone["name"]}, who=phone_state.PHONE + phone["id"],
                  key=phone_state.as_text(phone["key"]), machine=report.identity(), port=host.port,
                  c=phone_state.fingerprint())


def _greeting(number, phone, ops):
    return answer(number, protocol=PROTOCOL, studio_lock=__version__, machine=report.identity(), ops=list(ops),
                  device=phone and {"id": phone["id"], "name": phone["name"]})


# ---------------------------------------------------------------- a paired phone

class Visit:
    """A paired phone's connection, from its proof to its end."""

    def __init__(self, host, line, phone):
        self.host, self.line, self.phone = host, line, phone

    def run(self):
        """Answer until the phone goes, says nothing for 2 minutes, or may not stay."""
        left, last = float(AT_ONCE), time.monotonic()
        phone_state.note_seen(self.phone["id"])
        for request in self.line.requests(lambda: last + IDLE_SECONDS):
            if not self.host.knows(self.phone["id"]):
                break
            if request is WAITING:
                continue
            left = min(AT_ONCE, left + (time.monotonic() - last) * A_SECOND)
            last = time.monotonic()
            if left < 1:
                self.line.send(refusal(_id_of(request), "slow_down", "at most one request a second"))
                self.host.ended.wait(0.5)               # or answering a phone that never pauses would keep a processor busy
                continue
            left -= 1
            said = self._answer(request)
            if said is None:
                break
            self.line.send(said)
            phone_state.note_seen(self.phone["id"])
        self._say_revoked()

    def _say_revoked(self):
        """Tell the phone that it was forgotten or Phone link was turned off, only when the signed file says so now: an app
        that hears this throws its key away. For any other end the connection just closes."""
        state = phone_state.load()
        there = state["on"] and any(phone["id"] == self.phone["id"] for phone in state["devices"])
        if there or state["refused"] or not os.path.lexists(phone_state.file_path()):
            return
        self.line.send({"v": PROTOCOL, "ok": False, "event": "revoked", "error": "revoked",
                        "message": "this phone was forgotten or Phone link was turned off"})

    def _answer(self, request):
        """What to say to one request; None when the connection has to end instead."""
        number, op = _id_of(request), request.get("op") if isinstance(request, dict) else None
        if not isinstance(op, str):
            return refusal(number, "bad_request", "one JSON object per line, with an op")
        if op not in OPS:
            return refusal(number, "unknown_op", "this Studio Lock knows: " + ", ".join(OPS))
        try:
            return getattr(self, "_" + op)(number, request)
        except (board.BoardError, OSError) as error:
            return refusal(number, "busy", "%s; ask again in a moment" % error)

    def _hello(self, number, request):
        return _greeting(number, self.phone, OPS)

    def _ping(self, number, request):
        return answer(number)

    def _report(self, number, request):
        etag, document = self.host.report.now()
        return answer(number, etag=etag, report=document)

    def _watch(self, number, request):
        """Wait until the report isn't the one the phone has, or the time it gave is up."""
        seconds = request.get("seconds")
        seconds = max(1, min(WATCH_SECONDS, seconds)) if type(seconds) in (int, float) else WATCH_SECONDS
        until = time.monotonic() + seconds
        while True:
            etag, document = self.host.report.now()
            if etag != request.get("etag"):
                return answer(number, changed=True, etag=etag, report=document)
            if time.monotonic() >= until:
                return answer(number, changed=False, etag=etag)
            if self.host.ended.wait(0.5) or not self.host.knows(self.phone["id"]):
                return None

    def _mode(self, number, request):
        """Turn the person's switch, as far as that asks agents for less."""
        mode, glass = request.get("mode"), person.switch()["mode"] == "glass"
        if mode not in ("normal", "using", "paused"):
            return refusal(number, "bad_request", "mode is using or paused")
        if glass and mode != "paused":
            return refusal(number, "lockdown", "the glass is broken: click Restore on the Studio Lock page")
        by = "phone: " + self.phone["name"]
        if not glass and not person.turn(mode, None, lambda: False, by):   # broken glass is paused already
            return refusal(number, "loosen", "only the person gives agents more room, in their own terminal",
                           how="studio_lock mode %s" % mode)
        self.host.report.forget()
        return answer(number, mode=dict(person.switch(), mode=mode, by=by))

    def _reorder(self, number, request):
        job, before = request.get("move"), request.get("before")
        if not isinstance(job, str) or not isinstance(before, str) or job == before:
            return refusal(number, "bad_request", "reorder needs move and before: two waiting jobs' names")
        if not turns.move(job, before):
            return refusal(number, "not_waiting", "one of these two jobs is not waiting any more")
        self.host.report.forget()
        return answer(number)
