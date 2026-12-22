"""Studio Lock 4, Phone link: off by default, turned on and paired only by the person, TLS-PSK on the person's own
network, single-use pairing, revocation, discovery that never answers strangers, redaction, limits, and the QR code
encoder. Real sockets on 127.0.0.1 with Python's own TLS-PSK client. Run: python -m unittest discover tests."""
import base64
import hashlib
import hmac
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, Base, ago, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

SUPPORTED = sl.phone_support() is None
NEEDS_PSK = unittest.skipUnless(SUPPORTED, "Phone link needs Python 3.13 or newer with TLS-PSK")


def free_port():
    """A port free for both TCP and UDP. Windows hands out ports one after another and may reserve a whole range for
    one protocol only (Hyper-V), so both protocols take turns picking."""
    for i in range(100):
        first, second = (socket.SOCK_STREAM, socket.SOCK_DGRAM) if i % 2 == 0 else (socket.SOCK_DGRAM,
                                                                                     socket.SOCK_STREAM)
        t = socket.socket(socket.AF_INET, first)
        t.bind(("127.0.0.1", 0))
        port = t.getsockname()[1]
        t.close()
        u = socket.socket(socket.AF_INET, second)
        try:
            u.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            u.close()
    raise RuntimeError("no free port")


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Conn:
    """A phone, as PHONE-LINK.md describes it: TLS-PSK, then one JSON object per line each way."""
    def __init__(self, port, identity, key, tls12=False, ciphers="ECDHE-PSK-CHACHA20-POLY1305"):
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        if tls12:
            ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers(ciphers)
        ctx.set_psk_client_callback(lambda hint: (identity, key))
        self.s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=10))
        self.buf, self.n = b"", 0

    def line(self, timeout=10):
        self.s.settimeout(timeout)
        while b"\n" not in self.buf:
            chunk = self.s.recv(65536)
            if not chunk:
                return None
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def ask(self, op, **more):
        self.n += 1
        self.s.sendall((json.dumps(dict({"op": op, "id": self.n}, **more)) + "\n").encode())
        return self.line(timeout=40)

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


class PhoneBase(Base):
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.env.update(STUDIO_LOCK_FAKE_PHONE_BIND="127.0.0.1",
                        STUDIO_LOCK_FAKE_PHONE_ADDRS="192.168.1.20,100.101.102.103,8.8.8.8,fd7a:115c:a1e0::5")
        self.in_home()
        self.hosts = []

    def host(self):
        h = sl.PhoneHost(None, "test").start()
        self.hosts.append(h)
        self.addCleanup(h.stop)
        return h

    def until(self, fn, seconds=5.0):
        end = time.time() + seconds
        while time.time() < end:
            if fn():
                return True
            time.sleep(0.05)
        return False

    def open_port(self):
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
            return True
        except OSError:
            return False

    def open_pairing(self):
        with mock.patch.object(sl, "person_confirms", return_value=(True, None)):
            pa = sl.phone_open_pairing(self.port)
        return pa

    def on_and_listening(self):
        pa = self.open_pairing()
        h = self.host()
        self.assertTrue(self.until(lambda: h.listening), "Phone link didn't start listening")
        return pa, h

    def pair(self, pa, name="Pixel 8"):
        secret = sl.phone_pairing_secret(pa)
        c = Conn(self.port, "slp1:p:" + pa["id"], secret)
        got = c.ask("pair", name=name)
        c.close()
        self.assertTrue(got["ok"], got)
        return got["identity"], unb64(got["key"]), got

    def paired(self):
        pa, h = self.on_and_listening()
        ident, key, _ = self.pair(pa)
        # The host sees the pairing connection close a moment later (on Windows sometimes after the test's next
        # connections open), and counts it against the per-address cap until then: wait for it to go.
        self.assertTrue(self.until(lambda: not any(c["est"] for c in list(h.conns.values()))))
        return h, ident, key

    def refused(self, *a, **k):
        try:
            c = Conn(*a, **k)
        except OSError:                                 # ssl.SSLError and a closed connection are both OSErrors
            return True
        try:
            return c.ask("ping") is None
        except OSError:
            return True
        finally:
            c.close()


class OffByDefault(PhoneBase):
    def test_nothing_listens_and_nothing_is_written_until_the_person_turns_it_on(self):
        h = sl.PhoneHost(None, "test")
        self.assertFalse(h.refresh())
        self.assertEqual(h.listening, [])
        self.assertFalse(os.path.exists(os.path.join(self.home + "-private", "phones.json")))
        self.assertEqual(sl.phone_summary(), {"on": False, "phones": 0})
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.port), timeout=2).close()

    def test_the_report_says_off(self):
        code, out = self.cli("report")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out[:out.rindex("}") + 1])["phone"], {"on": False, "phones": 0})   # (then
        #                                                         standard error: report's no-board-yet note)

    def test_a_phones_file_written_by_hand_is_ignored(self):
        with open(sl.person_path("phones.json"), "w") as f:
            json.dump({"data": {"on": True, "port": self.port, "devices": [{"id": "a" * 32, "name": "x"}]},
                       "sig": "0" * 64}, f)
        st = sl.load_phones()
        self.assertFalse(st["data"]["on"])
        self.assertEqual(st["data"]["devices"], [])
        self.assertIn("changed outside Studio Lock", st["ignored"])
        h = sl.PhoneHost(None, "test")
        self.assertFalse(h.refresh())
        self.assertEqual(h.listening, [])

    def test_the_service_and_dashboard_hosts_stay_closed_while_off(self):
        h = self.host()
        time.sleep(1.5)
        self.assertEqual(h.listening, [])


class OnlyThePersonTurnsItOn(PhoneBase):
    def test_an_agent_cannot_pair_or_turn_it_on(self):
        for args in (("phone", "pair", "--port", str(self.port)), ("phone", "on")):
            code, out = self.cli(*args, env={"CLAUDECODE": "1"})
            self.assertNotEqual(code, 0, out)
        self.assertFalse(sl.load_phones()["data"]["on"])
        self.assertFalse(sl.load_phones()["data"]["pairing"])

    @NEEDS_PSK
    def test_without_a_terminal_it_is_refused_too(self):
        code, out = self.cli("phone", "pair", "--port", str(self.port))      # standard input is not a terminal
        self.assertEqual(code, 1, out)
        self.assertIn("not changed", out)
        self.assertFalse(sl.load_phones()["data"]["on"])

    def test_the_dashboard_asks_at_its_own_terminal_and_shows_no_code_to_an_agent(self):
        port = free_port()
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(port)],
                             stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=self.cwd,
                             env=dict(self.env, CLAUDECODE="1"), encoding="utf-8", errors="replace")
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        line = p.stdout.readline()
        import re
        key = re.search(r"\?t=([\w-]+)", line).group(1)
        base = "http://127.0.0.1:%d" % port
        req = urllib.request.Request(base + "/api/phone/pair", data=b"{}", method="POST", headers={
            "x-studio-token": key, "origin": base, "content-type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.assertIn(json.loads(opener.open(req, timeout=10).read())["pairing"]["state"], ("asking", "refused"))
        got = None
        for _ in range(100):
            got = json.loads(opener.open(urllib.request.Request(base + "/api/phone", headers={
                "x-studio-token": key}), timeout=10).read())
            if got["pairing"]["state"] != "asking":
                break
            time.sleep(0.1)
        self.assertEqual(got["pairing"]["state"], "refused", got)
        self.assertNotIn("qr", got["pairing"])
        self.assertFalse(got["on"])
        self.assertFalse(sl.load_phones()["data"]["on"])
        bad = urllib.request.Request(base + "/api/phone/pair", data=b"{}", method="POST", headers={
            "x-studio-token": key, "origin": "http://evil.example", "content-type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError):
            opener.open(bad, timeout=10)

    def test_off_on_a_fresh_install_writes_nothing(self):
        code, out = self.cli("phone", "off")
        self.assertEqual(code, 0, out)
        for f in ("phones.json", "person.key"):
            self.assertFalse(os.path.exists(os.path.join(self.home, f)), f)

    def test_off_and_forget_ask_for_less_so_anyone_may(self):
        def add(d):
            d["on"] = True
            d["devices"].append({"id": "b" * 32, "name": "Old phone", "paired": sl.iso()})
        sl.change_phones(add)
        code, out = self.cli("phone", "forget", "Old phone", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, out)
        code, out = self.cli("phone", "off", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, out)
        d = sl.load_phones()["data"]
        self.assertEqual((d["on"], d["devices"]), (False, []))


@NEEDS_PSK
class Pairing(PhoneBase):
    def test_scan_pair_connect(self):
        pa, h = self.on_and_listening()
        view = sl.phone_pairing_view({}, pa)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(view["uri"]).query)
        self.assertTrue(view["uri"].startswith("b7sl://pair?v=1&id="))
        self.assertEqual(q["p"], [str(self.port)])
        self.assertEqual(q["i"], ["slp1:p:" + pa["id"]])
        self.assertEqual(unb64(q["s"][0]), sl.phone_pairing_secret(pa))
        self.assertEqual(len(q["s"][0]), 43)
        c = Conn(self.port, q["i"][0], unb64(q["s"][0]))
        hello = c.ask("hello")
        self.assertEqual(hello["ops"], ["hello", "pair"])
        self.assertEqual(c.ask("report")["error"], "not_paired")   # nothing but pairing on a pairing connection
        c.close()
        self.assertTrue(sl.load_phones()["data"]["pairing"]["used"])   # the first connection burned it
        pa2 = self.open_pairing()
        ident, key, got = self.pair(pa2, name="Karim's Pixel\n<b>")
        self.assertEqual(got["device"]["name"], "Karim's Pixel<b>")
        self.assertEqual(got["machine"]["id"], sl.machine_identity()["id"])
        d = Conn(self.port, ident, key)
        hello = d.ask("hello")
        self.assertTrue(hello["ok"])
        self.assertEqual(hello["device"]["name"], "Karim's Pixel<b>")
        self.assertIn("reorder", hello["ops"])
        r = d.ask("report")
        self.assertEqual(r["report"]["schema"], 1)
        self.assertEqual(r["report"]["machine"]["id"], sl.machine_identity()["id"])
        self.assertEqual(r["report"]["phone"], {"on": True, "phones": 1})
        d.close()
        raw = open(os.path.join(self.home + "-private", "phones.json")).read()
        self.assertNotIn(got["key"], raw)                           # no secret is stored: they derive from person.key
        self.assertNotIn(b64(sl.phone_pairing_secret(pa2)), raw)

    def test_the_pairing_secret_works_once_and_the_next_phone_is_told_why(self):
        pa, h = self.on_and_listening()
        self.pair(pa)
        c = Conn(self.port, "slp1:p:" + pa["id"], sl.phone_pairing_secret(pa))   # the person's own phone, second
        got = c.line()
        self.assertEqual((got["ok"], got["error"]), (False, "code_used"))
        self.assertIn("already used by another device", got["message"])
        self.assertIsNone(c.line())
        c.close()
        self.assertEqual(len(sl.load_phones()["data"]["devices"]), 1)

    def test_a_pairing_that_runs_out_with_no_phone_turns_phone_link_off(self):
        pa, h = self.on_and_listening()
        sl.change_phones(lambda d: d["pairing"].update(expires=int(time.time()) - 1))
        self.assertTrue(self.until(lambda: not h.listening))
        d = sl.load_phones()["data"]
        self.assertEqual((d["on"], d["pairing"]), (False, None))

    def test_a_used_pairing_stays_long_enough_for_its_phone_to_finish(self):
        pa, h = self.on_and_listening()
        sl.change_phones(lambda d: d["pairing"].update(used=True, expires=int(time.time()) - 10))
        h.refresh()
        self.assertTrue(sl.load_phones()["data"]["pairing"])         # within 35 seconds of running out: kept
        sl.change_phones(lambda d: d["pairing"].update(expires=int(time.time()) - 40))
        h.refresh()
        self.assertIsNone(sl.load_phones()["data"]["pairing"])

    def test_a_pairing_turns_phone_link_off_only_if_it_turned_it_on(self):
        pa = self.open_pairing()
        self.assertTrue(sl.load_phones()["data"]["pairing"]["turned_on"])
        second = self.open_pairing()                                 # already on: this one didn't turn it on
        self.assertFalse(sl.load_phones()["data"]["pairing"]["turned_on"])
        sl.phone_close_pairing(second["id"])
        self.assertTrue(sl.load_phones()["data"]["on"])

    def test_networks_are_looked_at_again_every_minute(self):
        h = sl.PhoneHost(None, "test")
        h.load_state()
        marker = ["marker"]
        with mock.patch.object(sl, "phone_networks", return_value=marker):
            h.load_state()
            self.assertNotEqual(h.nets, marker)                      # within the minute: unchanged
            h.nets_at -= 61
            h.load_state()
            self.assertEqual(h.nets, marker)

    def test_a_pairing_that_runs_out_after_a_phone_keeps_phone_link_on(self):
        h, ident, key = self.paired()
        sl.change_phones(lambda d: d["pairing"].update(expires=int(time.time()) - 40))   # used, and past its 35 s
        self.assertTrue(self.until(lambda: sl.load_phones()["data"]["pairing"] is None))
        self.assertTrue(sl.load_phones()["data"]["on"])
        self.assertTrue(h.listening)

    def test_unknown_identities_fail_exactly_like_wrong_keys(self):
        import ssl
        h, ident, key = self.paired()

        def why(identity, k, tls12):
            try:
                Conn(self.port, identity, k, tls12=tls12).close()
            except ssl.SSLError as e:
                return e.reason
            return "connected"
        for tls12 in (False, True):
            wrong = why(ident, b"w" * 32, tls12)
            self.assertNotEqual(wrong, "connected")
            for stranger in ("slp1:d:" + "e" * 32, "slp1:p:" + "0" * 16, "nobody", "x" * 100):
                self.assertEqual(why(stranger, key, tls12), wrong, (stranger, tls12))

    def test_the_pairing_secret_expires(self):
        self.on_and_listening()
        pa = {"id": "c" * 16, "expires": int(time.time()) + 1}

        def go(d):
            d["pairing"] = dict(pa)
        sl.change_phones(go)
        time.sleep(1.6)
        self.assertTrue(self.refused(self.port, "slp1:p:" + pa["id"], sl.phone_pairing_secret(pa)))
        self.assertEqual(sl.load_phones()["data"]["devices"], [])

    def test_wrong_keys_and_strangers_are_refused(self):
        h, ident, key = self.paired()
        self.assertTrue(self.refused(self.port, ident, b"x" * 32))
        self.assertTrue(self.refused(self.port, ident, b"x" * 32, tls12=True))
        self.assertTrue(self.refused(self.port, "slp1:d:" + "e" * 32, key))
        self.assertTrue(self.refused(self.port, "slp1:p:" + "0" * 16, key))
        c = Conn(self.port, ident, key)                             # the right key still works
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    def test_tls_12_ecdhe_psk_works_and_plain_psk_never(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key, tls12=True)
        self.assertEqual(c.s.version(), "TLSv1.2")
        self.assertEqual(c.s.cipher()[0], "ECDHE-PSK-CHACHA20-POLY1305")
        self.assertTrue(c.ask("ping")["ok"])
        c.close()
        for weak in ("PSK-AES128-GCM-SHA256", "PSK-CHACHA20-POLY1305", "DHE-PSK-AES128-GCM-SHA256",
                     "ECDHE-PSK-AES128-CBC-SHA256"):
            self.assertTrue(self.refused(self.port, ident, key, tls12=True, ciphers=weak), weak)
        c = Conn(self.port, ident, key)
        self.assertEqual(c.s.version(), "TLSv1.3")
        c.close()

    def test_tls_13_psk_without_ecdhe_is_refused(self):
        h, ident, key = self.paired()
        import ssl
        ctl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)           # a control: the same server with psk_ke allowed
        ctl.set_ciphers(sl.PHONE_CIPHERS)
        ctl.set_psk_server_callback(lambda i: key)
        ctl.options |= 0x400
        self.assertEqual(psk_ke_only(ctl, ident, key)[:1], b"\x16")     # a ServerHello: the hello is well formed
        self.assertEqual(psk_ke_only(None, ident, key, port=self.port)[:1], b"\x15")   # Studio Lock: an alert
        self.assertFalse(h.context({}).options & 0x400)

    def test_no_session_tickets(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        c.ask("ping")
        self.assertFalse(getattr(c.s.session, "has_ticket", False))
        c.close()

    def test_a_second_pairing_while_one_phone_is_paired_adds_a_second_phone(self):
        pa, h = self.on_and_listening()
        self.pair(pa)
        self.pair(self.open_pairing(), name="Tablet")
        self.assertEqual([x["name"] for x in sl.load_phones()["data"]["devices"]], ["Pixel 8", "Tablet"])

    def test_phone_pair_waits_for_the_phone_and_says_who_paired(self):
        self.host()                                     # a second host: the two never fight over the port
        out = {}

        def run():
            with mock.patch.object(sl, "print", create=True):
                out["code"] = sl.phone_pair(None, {}, self.port, [], serve_after=False, until=time.time() + 20)
        t = threading.Thread(target=run)
        t.start()
        self.assertTrue(self.until(lambda: sl.load_phones()["data"]["pairing"] and self.open_port(), 10))
        pa = dict(sl.load_phones()["data"]["pairing"])
        self.pair(pa)
        t.join(20)
        self.assertEqual(out.get("code"), 0)
        self.assertTrue(sl.load_phones()["data"]["pairing"]["used"])

    def test_the_terminal_says_who_paired_and_how_to_undo_it(self):
        line = sl.phone_paired_line("Pixel 8", "0123456789abcdef0123456789abcdef")
        self.assertIn("Paired: Pixel 8, just now", line)
        self.assertIn("studio_lock phone forget 01234567", line)


@NEEDS_PSK
@unittest.skipIf(os.name == "nt", "a pseudo-terminal: POSIX")
class DashboardPairing(PhoneBase):
    """The whole dashboard path with a real terminal: the page asks, the word is typed back at the dashboard's own
    terminal, the code appears, a phone pairs, the page says so."""
    def start_pairing(self):
        if sl.agent_here():
            self.skipTest("these tests run inside an agent here, so the terminal check refuses (as it should)")
        import pty
        import re
        import select
        sl.change_phones(lambda d: d.update(port=self.port))
        dash = free_port()
        pid, fd = pty.fork()
        if pid == 0:                                    # the dashboard, in a terminal of its own
            os.chdir(self.cwd)
            os.execve(sys.executable, [sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(dash)],
                      self.env)
        self.addCleanup(lambda: (os.kill(pid, 9), os.waitpid(pid, 0)))
        seen, done = [b""], threading.Event()

        def drain():                                    # the terminal is always read, so the dashboard never blocks
            while not done.is_set():
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        seen[0] += os.read(fd, 4096)
                    except OSError:
                        return
        threading.Thread(target=drain, daemon=True).start()
        self.addCleanup(done.set)

        at = [0]

        def read_until(rx, seconds=20):
            """The next match after the last one: the terminal is read in order."""
            end = time.time() + seconds
            while time.time() < end:
                m = re.compile(rx).search(seen[0], at[0])
                if m:
                    at[0] = m.end()
                    return m
                time.sleep(0.05)
            self.fail("not shown in the terminal: %r (saw %r)" % (rx, seen[0][-400:]))
        key = read_until(rb"\?t=([\w-]+)").group(1).decode()   # (it asks nothing for itself: no reordering)
        base = "http://127.0.0.1:%d" % dash
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def get(session=None):
            h = {"x-studio-token": key}
            if session:
                h["x-studio-pairing"] = session
            return json.loads(opener.open(urllib.request.Request(base + "/api/phone", headers=h), timeout=10).read())

        def post(route, body=b"{}"):
            return json.loads(opener.open(urllib.request.Request(base + route, data=body, method="POST", headers={
                "x-studio-token": key, "origin": base, "content-type": "application/json"}), timeout=10).read())
        self.assertNotIn("qr", get()["pairing"])
        asked = post("/api/phone/pair")
        session, tag = asked["session"], asked["tag"]
        self.assertTrue(session)
        self.assertRegex(tag, r"^[a-z]+ [a-z]+$")
        m = read_until(rb'showing "([a-z]+ [a-z]+)" asks to pair a phone[^\n]*\n?[^\n]*?Type (\w+) and press Enter')
        self.assertEqual(m.group(1).decode(), tag)                 # the terminal names the page that asked
        word = m.group(2)
        self.assertNotEqual(get(session)["pairing"]["state"], "ready")   # nothing to scan before the yes
        os.write(fd, word + b"\n")
        self.assertTrue(self.until(lambda: get()["pairing"]["state"] == "ready", 15), get())
        self.assertNotIn("qr", get()["pairing"])                    # the page key alone doesn't show the code
        self.assertNotIn("qr", get("x" * 32)["pairing"])
        view = get(session)
        self.assertTrue(view["on"])
        self.assertTrue(all(set(r) <= {"0", "1"} for r in view["pairing"]["qr"]))
        return dict(get=get, post=post, session=session, read_until=read_until, pid=pid)

    def test_pair_a_phone_from_the_page(self):
        t = self.start_pairing()
        pa = sl.load_phones()["data"]["pairing"]
        self.assertTrue(self.until(self.open_port, 10))
        ident, key, got = self.pair(pa, name="Pixel 8")
        self.assertNotIn("qr", t["get"](t["session"])["pairing"])   # used: the code is gone from the page too
        self.assertTrue(self.until(lambda: t["get"]()["pairing"]["state"] == "paired", 10))
        view = t["get"]()
        self.assertEqual((view["pairing"]["name"], view["pairing"]["device"]), ("Pixel 8", got["device"]["id"]))
        self.assertEqual(view["phones"], 1)
        t["read_until"](rb"Paired: Pixel 8, just now")
        c = Conn(self.port, "slp1:p:" + pa["id"], sl.phone_pairing_secret(pa))   # the real phone, too late
        self.assertEqual(c.line()["error"], "code_used")
        c.close()
        self.assertEqual(t["post"]("/api/phone/forget", json.dumps({"device": got["device"]["id"]}).encode()),
                         {"forgot": True})                          # "Not my phone? Forget it"
        self.assertEqual(sl.load_phones()["data"]["devices"], [])
        self.assertTrue(self.refused(self.port, ident, key))

    def test_stopping_the_dashboard_ends_its_pairing(self):
        import signal
        t = self.start_pairing()
        os.kill(t["pid"], signal.SIGINT)
        self.assertTrue(self.until(lambda: sl.load_phones()["data"]["pairing"] is None, 10))
        self.assertFalse(sl.load_phones()["data"]["on"])            # no phone was paired: off again


@NEEDS_PSK
class DashboardPairingFlow(PhoneBase):
    """The dashboard's "Pair a phone" flow without a terminal: the person's answer is stood in for."""
    def dash(self):
        d = sl.DashPhone(None)
        self.addCleanup(d.stop)
        return d

    def test_the_question_names_the_page_and_a_second_request_cancels_both(self):
        asked, answer = [], threading.Event()

        def confirms(what, **k):
            asked.append(what)
            answer.wait(10)
            return True, None
        d = self.dash()
        with mock.patch.object(sl, "person_confirms", confirms):
            first = d.ask()
            self.assertTrue(self.until(lambda: asked))
            self.assertIn('showing "%s"' % first["tag"], asked[0])
            second = d.ask()                                        # another page, or an agent with the key
            self.assertEqual(second["pairing"]["state"], "canceled")
            self.assertIsNone(second["session"])
            self.assertIn("two requests at once", second["pairing"]["why"])
            answer.set()                                            # the yes comes for the canceled one
            time.sleep(0.5)
        self.assertEqual(d.view(first["session"])["pairing"]["state"], "canceled")
        self.assertNotIn("qr", d.view(first["session"])["pairing"])
        st = sl.load_phones()["data"]
        self.assertEqual((st["on"], st["pairing"]), (False, None))  # nothing was opened

    def test_a_second_request_while_ready_closes_the_open_pairing(self):
        d = self.dash()
        with mock.patch.object(sl, "person_confirms", return_value=(True, None)):
            first = d.ask()
            self.assertTrue(self.until(lambda: d.view(first["session"])["pairing"].get("qr")))
            self.assertTrue(sl.load_phones()["data"]["pairing"])
            d.ask()
        self.assertTrue(self.until(lambda: sl.load_phones()["data"]["pairing"] is None))
        self.assertFalse(sl.load_phones()["data"]["on"])
        self.assertNotIn("qr", d.view(first["session"])["pairing"])

    def test_trouble_in_the_flow_is_shown_and_a_new_click_works(self):
        d = self.dash()
        with mock.patch.object(sl, "person_confirms", side_effect=RuntimeError("boom")):
            d.ask()
            self.assertTrue(self.until(lambda: d.view()["pairing"]["state"] == "refused"))
        self.assertIn("boom", d.view()["pairing"]["why"])
        with mock.patch.object(sl, "person_confirms", return_value=(False, "the word didn't match")):
            again = d.ask()
            self.assertTrue(again["session"])
            self.assertTrue(self.until(lambda: d.view()["pairing"].get("why") == "the word didn't match"))


def slow_phone(port, identity, key, delay):
    """A phone far away: its first message goes at once, every later one after `delay` seconds (a slow round trip).
    True when it got in and a ping came back."""
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    ctx.set_ciphers("ECDHE-PSK-CHACHA20-POLY1305")
    ctx.set_psk_client_callback(lambda hint: (identity, key))
    inc, out = ssl.MemoryBIO(), ssl.MemoryBIO()
    obj = ctx.wrap_bio(inc, out, server_side=False)
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    except OSError:
        return False
    first = [True]

    def flush():
        data = out.read()
        if data:
            if not first[0]:
                time.sleep(delay)
            first[0] = False
            sock.sendall(data)

    def pump():
        chunk = sock.recv(65536)
        if not chunk:
            raise OSError("closed")
        inc.write(chunk)
    try:
        while True:
            try:
                obj.do_handshake()
                break
            except ssl.SSLWantReadError:
                flush()
                pump()
        flush()
        obj.write(b'{"op":"ping","id":1}\n')
        flush()
        got = b""
        while b"\n" not in got:
            try:
                got += obj.read(65536)
            except ssl.SSLWantReadError:
                pump()
        return b'"ok":true' in got
    except (OSError, ssl.SSLError):
        return False
    finally:
        sock.close()


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def psk_ke_only(server_ctx, identity, key, port=None):
    """A TLS 1.3 ClientHello that offers its PSK with psk_ke only (no (EC)DHE, no key share): the first bytes the
    server answers. Written out here, in the test only, because no TLS library lets a client ask for that."""
    def label(secret, name, ctx, n=32):
        full = b"tls13 " + name
        info = struct.pack(">H", n) + bytes([len(full)]) + full + bytes([len(ctx)]) + ctx
        return hmac.new(secret, info + b"\x01", "sha256").digest()[:n]

    def ext(t, body):
        return struct.pack(">HH", t, len(body)) + body
    ident = identity.encode()
    exts = ext(43, b"\x02\x03\x04") + ext(45, b"\x01\x00")
    ids = struct.pack(">H", len(ident) + 6) + struct.pack(">H", len(ident)) + ident + b"\x00\x00\x00\x00"
    psk_len = len(ids) + 35
    body = (b"\x03\x03" + os.urandom(32) + b"\x20" + os.urandom(32) + b"\x00\x02\x13\x01\x01\x00" +
            struct.pack(">H", len(exts) + 4 + psk_len) + exts + struct.pack(">HH", 41, psk_len) + ids)
    trunc = b"\x01" + (len(body) + 35).to_bytes(3, "big") + body
    early = hmac.new(b"\x00" * 32, key, "sha256").digest()
    finished = label(label(early, b"ext binder", hashlib.sha256(b"").digest()), b"finished", b"")
    hs = trunc + b"\x00\x21\x20" + hmac.new(finished, hashlib.sha256(trunc).digest(), "sha256").digest()
    ls = None
    if server_ctx is not None:
        ls = socket.socket()
        ls.bind(("127.0.0.1", 0))
        ls.listen()
        port = ls.getsockname()[1]

        def serve():
            c, _ = ls.accept()
            try:
                server_ctx.wrap_socket(c, server_side=True)
            except OSError:
                pass
            finally:
                c.close()
        t = threading.Thread(target=serve)
        t.start()
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        s.sendall(b"\x16\x03\x01" + struct.pack(">H", len(hs)) + hs)
        return s.recv(5)
    except OSError:
        return b""
    finally:
        s.close()
        if ls is not None:
            t.join(10)
            ls.close()


@NEEDS_PSK
class Revocation(PhoneBase):
    def test_forget_ends_a_live_connection_and_refuses_the_next(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        code, out = self.cli("phone", "forget", "Pixel 8")
        self.assertEqual(code, 0, out)
        t0 = time.time()
        got = c.line(timeout=10)
        self.assertLess(time.time() - t0, 5)
        self.assertEqual((got or {}).get("event"), "revoked")
        self.assertIsNone(c.line(timeout=5))                        # and then the connection ends
        c.close()
        self.assertTrue(self.refused(self.port, ident, key))

    def test_forget_ends_a_watch_too(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        etag = c.ask("report")["etag"]
        c.n += 1
        c.s.sendall((json.dumps({"op": "watch", "etag": etag, "seconds": 30, "id": c.n}) + "\n").encode())
        time.sleep(0.5)
        sl.change_phones(lambda d: d.update(devices=[]))
        got = c.line(timeout=10)
        self.assertEqual((got or {}).get("event"), "revoked")
        c.close()

    def test_a_clean_restart_closes_without_a_word_and_the_phone_connects_again(self):
        h, ident, key = self.paired()
        idle, watching = Conn(self.port, ident, key), Conn(self.port, ident, key)
        self.assertTrue(idle.ask("ping")["ok"])
        etag = watching.ask("report")["etag"]
        watching.s.sendall((json.dumps({"op": "watch", "etag": etag, "seconds": 30}) + "\n").encode())
        time.sleep(0.5)
        h.stop()                                                    # an update, or the service starting again
        for c in (watching, idle):
            try:
                self.assertIsNone(c.line(timeout=10))               # closed: never "revoked", which unpairs the app
            except ConnectionError:
                pass                                                # reset by the closing side: closed too
            c.close()
        h2 = self.host()
        self.assertTrue(self.until(lambda: h2.listening))
        c = Conn(self.port, ident, key)                             # the key the phone kept still works
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    def test_a_state_that_cant_be_read_for_a_moment_never_says_revoked(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        p = sl.person_path("phones.json")
        with open(p, "rb") as f:
            good = f.read()
        with open(p, "wb") as f:
            f.write(b"{")                                           # half written, or changed by hand
        self.assertTrue(self.until(lambda: not h.state["on"]))
        try:
            self.assertIsNone(c.line(timeout=10))
        except ConnectionError:
            pass
        c.close()
        with open(p, "wb") as f:
            f.write(good)
        self.assertTrue(self.until(lambda: h.state["on"] and h.listening))
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    def test_off_tells_a_connected_phone_then_closes(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        self.cli("phone", "off")
        self.assertEqual((c.line(timeout=10) or {}).get("event"), "revoked")
        self.assertIsNone(c.line(timeout=5))
        c.close()

    def test_off_closes_the_listener_and_on_opens_it_again(self):
        h, ident, key = self.paired()
        code, out = self.cli("phone", "off")
        self.assertEqual(code, 0, out)
        self.assertTrue(self.until(lambda: not h.listening))
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.port), timeout=2).close()
        with mock.patch.object(sl, "person_confirms", return_value=(True, None)):
            self.assertEqual(sl.phone_command(mock.Mock(action="on"), None), 0)
        self.assertTrue(self.until(lambda: h.listening))
        c = Conn(self.port, ident, key)                             # the paired phone needs no new code
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    def test_a_new_person_key_unpairs_every_phone(self):
        h, ident, key = self.paired()
        os.remove(os.path.join(self.home + "-private", "person.key"))
        self.assertTrue(self.until(lambda: not h.listening))
        self.assertTrue(self.refused(self.port, ident, key))


@NEEDS_PSK
class Discovery(PhoneBase):
    def probe(self, dk, nonce=None, data=None):
        nonce = nonce or os.urandom(16)
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.settimeout(1.5)
        try:
            u.sendto(data or b"SLD1" + nonce + hmac.new(dk, b"probe" + nonce, "sha256").digest(),
                     ("127.0.0.1", self.port))
            return u.recvfrom(256)[0]
        except (socket.timeout, TimeoutError, ConnectionResetError):
            return None
        finally:
            u.close()

    def test_a_paired_phone_finds_the_computer(self):
        h, ident, key = self.paired()
        dk = hmac.new(key, sl.PHONE_LABEL + b"discovery key", "sha256").digest()
        nonce = os.urandom(16)
        got = self.probe(dk, nonce)
        self.assertEqual(len(got), 38)
        self.assertEqual(got[:4], b"SLR1")
        self.assertEqual(struct.unpack(">H", got[4:6])[0], self.port)
        self.assertEqual(got[6:], hmac.new(dk, b"answer" + nonce + got[4:6], "sha256").digest())
        self.assertIsNone(self.probe(dk, nonce))                    # the same probe again: silence

    def test_strangers_get_silence(self):
        h, ident, key = self.paired()
        dk = hmac.new(key, sl.PHONE_LABEL + b"discovery key", "sha256").digest()
        self.assertIsNone(self.probe(b"y" * 32))                    # a key that isn't a paired phone's
        nonce = os.urandom(16)
        self.assertIsNone(self.probe(dk, data=b"SLD1" + nonce + b"\x00" * 32))
        self.assertIsNone(self.probe(dk, data=b"hello?"))
        self.assertIsNone(self.probe(dk, data=b"SLD1" + nonce + hmac.new(dk, b"probe" + nonce, "sha256").digest()
                                     + b"x"))                       # wrong length
        self.assertIsNotNone(self.probe(dk))                        # still answers the phone

    def test_probes_are_rate_limited(self):
        h, ident, key = self.paired()
        dk = hmac.new(key, sl.PHONE_LABEL + b"discovery key", "sha256").digest()
        answers = [self.probe(dk) for _ in range(8)]
        self.assertEqual(sum(1 for a in answers if a), sl.PHONE_PROBE_RATE[0])


@NEEDS_PSK
class WhatAPhoneMayDo(PhoneBase):
    def queue(self):
        a = {"owner": "web", "job": "unit tests", "type": "test", "resources": [], "cpu": 0, "mem_gb": 30, "gpu": False,
             "since": ago(3), "seen": sl.iso(), "expected_minutes": 10}
        b = {"owner": "art", "job": "renders", "type": "render", "resources": [], "cpu": 0, "mem_gb": 30,
             "gpu": False, "since": ago(2), "seen": sl.iso(), "expected_minutes": 10}
        self.board(holds=[self.hold(40, job="deploy --token=abc123supersecretvalue")], queue=[a, b])
        return a, b

    def test_redaction_applies_to_everything_sent(self):
        self.queue()
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        r = c.ask("report")["report"]
        c.close()
        text = json.dumps(r)
        self.assertNotIn("abc123supersecretvalue", text)
        self.assertIn("--token=***", r["running"][0]["job"])
        self.assertEqual(r["machine"]["id"], sl.machine_identity()["id"])   # Studio Lock's own ids stay whole

    def test_reorder_moves_a_waiting_job_like_a_nudge(self):
        a, b = self.queue()
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        r = c.ask("report")["report"]
        names = [w["name"] for w in r["waiting"]]
        last, first = names[-1], names[0]
        got = c.ask("reorder", move=last, before=first)
        self.assertTrue(got["ok"], got)
        pins = sl.load_priorities()["data"]["pins"]
        self.assertEqual((pins[-1]["a"], pins[-1]["b"]), (last, first))
        self.assertEqual([w["name"] for w in c.ask("report")["report"]["waiting"]][0], last)
        self.assertEqual(c.ask("reorder", move="q000000", before=first)["error"], "not_waiting")
        c.close()

    def test_mode_only_asks_for_less(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        self.assertEqual(c.ask("mode", mode="using")["mode"]["mode"], "using")
        got = c.ask("mode", mode="normal")
        self.assertEqual((got["ok"], got["error"], got["how"]), (False, "loosen", "studio_lock mode normal"))
        self.assertEqual(sl.mode_now()["mode"], "using")
        self.assertEqual(c.ask("mode", mode="paused")["mode"]["mode"], "paused")
        self.assertEqual(c.ask("priority", level="urgent")["error"], "unknown_op")
        c.close()

    def test_watch_returns_when_something_changes(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        etag = c.ask("report")["etag"]
        t0 = time.time()
        got = c.ask("watch", etag=etag, seconds=1)
        self.assertFalse(got["changed"])
        self.assertLess(time.time() - t0, 6)
        sl.set_mode("paused", by="test")
        time.sleep(sl.PHONE_REPORT_SECONDS + 0.1)
        got = c.ask("watch", etag=etag, seconds=5)
        self.assertTrue(got["changed"])
        self.assertEqual(got["report"]["mode"]["mode"], "paused")
        c.close()


@NEEDS_PSK
class Limits(PhoneBase):
    def test_a_request_over_16_kb_ends_the_connection(self):
        h, ident, key = self.paired()
        for tail in (b"", b"\n"):                                  # still arriving, or a whole line at once
            c = Conn(self.port, ident, key)
            c.s.sendall(b"x" * (sl.PHONE_LINE_MAX + 5000) + tail)
            got = c.line()
            self.assertEqual(got["error"], "too_large")
            self.assertIsNone(c.line())
            c.close()

    def test_an_answer_line_is_at_most_1_mib(self):
        big = {"schema": 1, "waiting": [{"name": "q%06d" % i, "job": "x" * 200} for i in range(9000)],
               "running": [{"job": "one"}], "machine": {"name": "Studio PC"}}
        h, ident, key = self.paired()
        with mock.patch.object(sl, "phone_report", lambda cfg: big):
            h.report_doc = None
            c = Conn(self.port, ident, key)
            c.n += 1
            c.s.sendall(b'{"op":"report","id":1}\n')
            got = c.line(timeout=30)
            self.assertTrue(got["ok"])
            self.assertLessEqual(len(json.dumps(got, separators=(",", ":"))) + 1, 1024 * 1024)
            self.assertEqual((got["report"]["cut"], got["report"]["running"]), (["waiting"], [{"job": "one"}]))
            self.assertEqual(got["report"]["waiting"][0]["name"], "q000000")
            self.assertTrue(c.ask("ping")["ok"])                    # the connection goes on
            c.close()
        self.assertEqual(len(big["waiting"]), 9000)
        self.assertNotIn(b'"cut"', sl._phone_line({"id": 1, "ok": True, "report": {"waiting": []}}))
        err = json.loads(sl._phone_line({"v": 1, "id": 7, "ok": True, "report": {"machine": "x" * 2 ** 20}}))
        self.assertEqual((err["id"], err["ok"], err["error"]), (7, False, "too_large"))
        self.assertEqual(sl.PHONE_ANSWER_MAX, 1024 * 1024)
        with open(os.path.join(ROOT, "PHONE-LINK.md"), encoding="utf-8") as f:
            self.assertIn("An answer line is at most 1 MiB", f.read())

    def test_deep_nesting_and_odd_ids(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        c.s.sendall(b"[" * 5000 + b"\n")
        self.assertEqual(c.line()["error"], "bad_request")
        for rid, echo in ((7, 7), ("abc", "abc"), ("x" * 65, None), (2 ** 60, None), (True, None), ([1], None),
                          ({"a": 1}, None), (1.5, None)):
            c.s.sendall((json.dumps({"op": "ping", "id": rid}) + "\n").encode())
            got = c.line()
            self.assertTrue(got["ok"])
            self.assertEqual(got["id"], echo, rid)
        c.close()

    def test_too_many_requests_are_slowed(self):
        h, ident, key = self.paired()
        c = Conn(self.port, ident, key)
        got = [c.ask("ping") for _ in range(sl.PHONE_BURST + 5)]
        self.assertTrue(any(g.get("error") == "slow_down" for g in got))
        c.close()

    def test_a_stranger_holding_connections_open_cannot_lock_the_phone_out(self):
        h, ident, key = self.paired()
        raw = [socket.create_connection(("127.0.0.1", self.port), timeout=5)
               for _ in range(sl.PHONE_MAX_HALF_OPEN_PER_IP + 1)]
        self.addCleanup(lambda: [s.close() for s in raw])
        try:
            raw[0].settimeout(3)
            self.assertEqual(raw[0].recv(10), b"")                  # the oldest made room, nothing said
        except (ConnectionResetError, ConnectionAbortedError):
            pass
        t0 = time.time()
        c = Conn(self.port, ident, key)                             # the phone still gets in, at once
        self.assertTrue(c.ask("ping")["ok"])
        self.assertLess(time.time() - t0, 2)
        c.close()

    def test_making_room_and_silence_are_never_counted_as_failures(self):
        h, ident, key = self.paired()
        with mock.patch.object(sl, "PHONE_HANDSHAKE_SECONDS", 1):
            raw = [socket.create_connection(("127.0.0.1", self.port), timeout=5)
                   for _ in range(sl.PHONE_MAX_HALF_OPEN_PER_IP * 3)]   # most are closed to make room, the rest time out
            self.addCleanup(lambda: [s.close() for s in raw])
            time.sleep(2.5)
        self.assertEqual(h.fails, {})
        self.assertNotIn("127.0.0.1", h.banned)
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    @unittest.skipUnless(sys.platform.startswith("linux"), "sources across 127.0.0.0/8: Linux")
    def test_a_rotating_address_flood_cannot_keep_a_slow_phone_out(self):
        h, ident, key = self.paired()
        stop, held = threading.Event(), []

        def flood():
            i = 0
            while not stop.is_set():
                i += 1
                s = socket.socket()
                try:
                    s.bind(("127.%d.%d.%d" % (1 + i // 65000 % 200, i // 250 % 250 + 1, i % 250 + 1), 0))
                    s.settimeout(0.5)
                    s.connect(("127.0.0.1", self.port))
                except OSError:
                    s.close()
                    continue
                held.append(s)
                while len(held) > 400:
                    held.pop(0).close()
        threads = [threading.Thread(target=flood, daemon=True) for _ in range(3)]
        for t in threads:
            t.start()
        self.addCleanup(lambda: [s.close() for s in list(held)])
        self.addCleanup(stop.set)
        time.sleep(1)
        got = [slow_phone(self.port, ident, key, delay=0.15) for _ in range(3)]
        stop.set()
        self.assertTrue(all(got), got)                              # every try got in, flood or not

    def test_ipv6_counts_per_64(self):
        self.assertEqual(sl.phone_addr_key("fd00:1:2:3:aaaa::1"), "fd00:1:2:3::/64")
        self.assertEqual(sl.phone_addr_key("fd00:1:2:3:bbbb::9"), "fd00:1:2:3::/64")
        self.assertEqual(sl.phone_addr_key("::ffff:192.168.1.5"), "192.168.1.5")
        self.assertEqual(sl.phone_addr_key("192.168.1.5"), "192.168.1.5")

    def test_finished_connections_are_capped(self):
        h, ident, key = self.paired()
        cs = [Conn(self.port, ident, key) for _ in range(sl.PHONE_MAX_CONN_PER_IP)]
        self.addCleanup(lambda: [c.close() for c in cs])
        for c in cs:
            self.assertTrue(c.ask("ping")["ok"])
        self.assertTrue(self.refused(self.port, ident, key))       # a fifth from the same address is closed

    def test_a_silent_connection_is_dropped_after_the_handshake_time(self):
        h, ident, key = self.paired()
        with mock.patch.object(sl, "PHONE_HANDSHAKE_SECONDS", 1):
            s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
            t0 = time.time()
            try:
                self.assertEqual(s.recv(10), b"")
            except (ConnectionResetError, ConnectionAbortedError):
                pass
            self.assertLess(time.time() - t0, 5)
            s.close()

    def test_repeated_failures_from_one_address_are_refused_for_a_while(self):
        h, ident, key = self.paired()
        for _ in range(sl.PHONE_FAILS[0]):
            self.refused(self.port, ident, b"z" * 32)
        self.assertTrue(self.until(lambda: "127.0.0.1" in h.banned))   # each failure is counted as its thread ends
        self.assertTrue(self.refused(self.port, ident, key))       # even the right key, for a minute
        h.banned.clear()
        c = Conn(self.port, ident, key)
        self.assertTrue(c.ask("ping")["ok"])
        c.close()

    def test_bans_expire_and_stay_bounded(self):
        h, ident, key = self.paired()
        with h.lock:
            h.banned.update({"10.0.0.%d" % i: time.time() - 1 for i in range(50)})
        h.refresh()
        self.assertFalse(any(k.startswith("10.0.0.") for k in h.banned if isinstance(k, str)))
        for i in range(sl.PHONE_BANNED_MAX + 200):
            h.fails[str(i)] = [time.time()] * sl.PHONE_FAILS[0]
            h.failed(str(i))
        self.assertLessEqual(len(h.banned), sl.PHONE_BANNED_MAX)

    def test_an_address_shared_by_several_phones_is_never_banned_whole(self):
        h, ident, key = self.paired()
        ident2, key2, _ = self.pair(self.open_pairing(), name="Tablet")
        for i, k in ((ident, key), (ident2, key2)):
            c = Conn(self.port, i, k)
            c.ask("ping")
            c.close()
        self.assertTrue(h.is_shared("127.0.0.1"))                   # two phones came from this one address
        for _ in range(sl.PHONE_FAILS[0]):
            self.refused(self.port, ident2, b"z" * 32)              # the tablet keeps failing (an old key)
        self.assertTrue(self.until(lambda: ("127.0.0.1", ident2) in h.banned))
        self.assertNotIn("127.0.0.1", h.banned)
        c = Conn(self.port, ident, key)                             # the phone still gets in
        self.assertTrue(c.ask("ping")["ok"])
        c.close()
        self.assertTrue(self.refused(self.port, ident2, key2))     # the tablet waits out its minute


class OwnNetworks(PhoneBase):
    def test_who_may_connect(self):
        nets = sl.phone_networks({})                                # this computer has Tailscale (fd7a:115c:a1e0::5)
        for ip in ("192.168.1.5", "10.1.2.3", "172.20.0.1", "127.0.0.1", "100.101.102.103", "fd7a:115c:a1e0::9",
                   "fe80::1%eth0", "::ffff:192.168.1.5", "::1"):
            self.assertTrue(sl.phone_peer_ok(ip, nets), ip)
        for ip in ("8.8.8.8", "203.0.113.5", "2001:4860::8888", "::ffff:8.8.8.8", "not an address"):
            self.assertFalse(sl.phone_peer_ok(ip, nets), ip)

    def test_shared_provider_addresses_count_only_with_tailscale_here(self):
        self.assertFalse(sl.phone_peer_ok("100.101.102.103", sl.phone_networks({}, tailscale=False)))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "192.168.1.20,100.101.102.103"}):
            self.assertFalse(sl.tailscale_here())                   # a 100.x address alone may be the provider's
            self.assertEqual(sl.phone_addresses({}), ["192.168.1.20"])
            self.assertTrue(sl.phone_peer_ok("100.101.102.103", sl.phone_networks(
                {"phone": {"networks": ["100.64.0.0/10"]}})))       # unless the person adds it
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "192.168.1.20,100.101.102.103,"
                                                                          "fd7a:115c:a1e0::5"}):
            self.assertTrue(sl.tailscale_here())

    def test_config_can_never_add_a_public_range(self):
        nets = sl.phone_networks({"phone": {"networks": ["0.0.0.0/0", "::/0", "8.8.8.0/24", "203.0.113.0/24",
                                                         "2001:4860::/32", "junk"] +
                                                        ["%d.0.0.0/8" % i for i in range(256)]}}, tailscale=False)
        for ip in ("8.8.8.8", "203.0.113.5", "1.1.1.1", "2001:4860::8888", "100.101.102.103"):
            self.assertFalse(sl.phone_peer_ok(ip, nets), ip)
        many = sl.phone_networks({"phone": {"networks": ["100.64.%d.0/24" % i for i in range(40)]}}, tailscale=False)
        self.assertEqual(len(many), len(sl.phone_networks({}, tailscale=False)) + sl.PHONE_NETWORKS_MAX)

    def test_addresses_are_found_without_a_name_lookup(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "0"}), \
                mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("a lookup")), \
                mock.patch.object(socket, "gethostbyname", side_effect=AssertionError("a lookup")):
            sl._local_addresses()
            sl.tailscale_here()

    def test_the_code_carries_the_home_and_tailscale_addresses(self):
        self.assertEqual(sl.phone_addresses({}), ["192.168.1.20", "100.101.102.103", "fd7a:115c:a1e0::5"])
        uri = sl.phone_pair_uri({"id": "f" * 32, "name": "Studio PC"}, sl.phone_addresses({}), 47823, b"\x00" * 32,
                                "0" * 16)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(uri).query)
        self.assertEqual(q["h"], ["192.168.1.20,100.101.102.103,fd7a:115c:a1e0::5"])
        self.assertEqual(q["n"], ["Studio PC"])

    def test_the_worked_example_in_phone_link_md(self):
        uri = sl.phone_pair_uri({"id": "8f14e45fceea167a5a36dedd4bea2543", "name": "Studio PC"},
                                ["192.168.1.20", "100.101.102.103", "fd7a:115c:a1e0::5"], 47823,
                                bytes(range(32)), "0123456789abcdef")
        self.assertEqual(uri, "b7sl://pair?v=1&id=8f14e45fceea167a5a36dedd4bea2543&n=Studio%20PC&h=192.168.1.20,"
                              "100.101.102.103,fd7a:115c:a1e0::5&p=47823&s=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwd"
                              "Hh8&i=slp1:p:0123456789abcdef")
        with open(os.path.join(HERE, "..", "PHONE-LINK.md"), encoding="utf-8") as f:
            self.assertIn(uri, f.read())

    def test_key_derivation_vectors_in_phone_link_md(self):
        pk = b"0" * 64
        dk = sl.phone_device_key("00112233445566778899aabbccddeeff", key=pk)
        disc = sl.phone_discovery_key(dk)
        with open(os.path.join(HERE, "..", "PHONE-LINK.md"), encoding="utf-8") as f:
            doc = f.read()
        self.assertIn(dk.hex(), doc)
        self.assertIn(disc.hex(), doc)
        self.assertIn(b64(dk), doc)
        nonce, port = bytes(range(16)), struct.pack(">H", 47823)
        self.assertIn((b"SLD1" + nonce + hmac.new(disc, b"probe" + nonce, "sha256").digest()).hex(), doc)
        self.assertIn((b"SLR1" + port + hmac.new(disc, b"answer" + nonce + port, "sha256").digest()).hex(), doc)

    def test_a_long_or_unusual_name_fits(self):
        uri = sl.phone_pair_uri({"id": "f" * 32, "name": "استوديو " * 10},
                                [], 47823, b"\x00" * 32, "0" * 16)
        n = urllib.parse.urlsplit(uri).query.split("&n=")[1].split("&")[0]
        self.assertLessEqual(len(n), 64)
        self.assertTrue(urllib.parse.unquote(n))


class OlderPython(PhoneBase):
    def test_phone_link_refuses_with_one_line_and_the_rest_works(self):
        env = {"STUDIO_LOCK_FAKE_OLD_PYTHON": "1"}
        for args in (("phone", "pair"), ("phone", "serve"), ("phone", "on")):
            code, out = self.cli(*args, env=env)
            self.assertEqual(code, 1, out)
            self.assertIn("Phone link needs Python 3.13 or newer", out)
        for args in (("phone", "list"), ("phone", "off"), ("report",), ("status",)):
            code, out = self.cli(*args, env=env)
            self.assertIn(code, (0, 1), out)
            self.assertNotIn("Traceback", out)

    def test_the_real_answer_for_this_python(self):
        if sys.version_info < (3, 13):
            self.assertEqual(sl.phone_support(), "Phone link needs Python 3.13 or newer")
        else:
            self.assertIn(sl.phone_support(), (None, "Phone link needs Python 3.13 or newer, with TLS-PSK in its ssl "
                                                     "module (this one has none)"))

    def test_an_old_python_host_never_listens_even_when_on(self):
        sl.change_phones(lambda d: d.update(on=True, port=self.port))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_OLD_PYTHON": "1"}):
            h = sl.PhoneHost(None, "test")
            self.assertFalse(h.refresh())
            self.assertEqual(h.listening, [])


class QrCode(unittest.TestCase):
    """The encoder against symbols made by another encoder (python-qrcode 8, the same masks) and read back by a
    scanner (zbar), frozen here as digests of the module rows."""

    @staticmethod
    def digest(m):
        return hashlib.sha256("\n".join("".join("1" if c else "0" for c in r) for r in m).encode()).hexdigest()[:16]

    HELLO_M0 = ["111111100110001111111", "100000101100001000001", "101110100101101011101", "101110100011001011101",
                "101110101100101011101", "100000100000101000001", "111111101010101111111", "000000000011100000000",
                "101010100101000010010", "001011000010001000011", "010100101110100011111", "110010000000001000010",
                "011010110010101010000", "000000001111010100111", "111111100011011100111", "100000100011110110000",
                "101110101011011100011", "101110100100001100110", "101110101110100010101", "100000100100001010010",
                "111111101110101100011"]

    def test_a_whole_small_symbol(self):
        m = sl.qr_matrix(b"hello", mask=0)
        self.assertEqual(["".join("1" if c else "0" for c in r) for r in m], self.HELLO_M0)

    def test_versions_and_capacities(self):
        for ver, most in ((1, 14), (2, 26), (5, 84), (9, 180), (10, 213), (15, 412), (20, 666), (40, 2331)):
            self.assertEqual(len(sl.qr_matrix(b"a" * most, mask=0)), ver * 4 + 17, ver)
            if ver < 40:
                self.assertEqual(len(sl.qr_matrix(b"a" * (most + 1), mask=0)), (ver + 1) * 4 + 17, ver)
        with self.assertRaises(ValueError):
            sl.qr_matrix(b"a" * 2332)

    def test_frozen_digests(self):
        for (data, mask), want in VECTORS.items():
            self.assertEqual(self.digest(sl.qr_matrix(data, mask)), want, (data[:20], mask))

    def test_finder_timing_and_format_are_where_scanners_look(self):
        m = sl.qr_matrix(b"b7sl://pair?v=1&id=8f14e45fceea167a5a36dedd4bea2543&n=Studio%20PC")
        n = len(m)
        for y0, x0 in ((0, 0), (0, n - 7), (n - 7, 0)):
            ring = [m[y0][x0 + i] for i in range(7)] + [m[y0 + 6][x0 + i] for i in range(7)]
            self.assertTrue(all(ring))
            self.assertTrue(m[y0 + 3][x0 + 3])
        self.assertEqual([m[6][x] for x in range(8, n - 8)], [x % 2 == 0 for x in range(8, n - 8)])
        self.assertTrue(m[n - 8][8])                                # the dark module

    def test_the_terminal_drawing(self):
        m = sl.qr_matrix(b"hi")
        plain = sl.qr_text(m, ansi=False, encoding="utf-8")
        self.assertEqual(len(plain.splitlines()), (len(m) + 9) // 2)              # two rows a line, in half blocks
        self.assertIn("\x1b[30;47m", sl.qr_text(m, ansi=True, encoding="utf-8"))
        old = sl.qr_text(m, ansi=False, encoding="cp1252")                         # a Windows console's code page
        self.assertEqual(len(old.splitlines()), len(m) + 9)
        self.assertEqual(set(old) - {"#", " ", "\n"}, set())


EXAMPLE = (b"b7sl://pair?v=1&id=8f14e45fceea167a5a36dedd4bea2543&n=Studio%20PC&h=192.168.1.20,100.101.102.103,"
           b"fd7a:115c:a1e0::5&p=47823&s=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8&i=slp1:p:0123456789abcdef")
ARABIC = "\u0627\u0633\u062a\u0648\u062f\u064a\u0648".encode("utf-8") * 15
VECTORS = {   # (data, mask or None for the lowest penalty): the first 16 hex digits of the rows' SHA-256
    (b"hello", 3): "75b99c66edebbd90", (b"hello", None): "52a7aa67e7296ede",
    (EXAMPLE, 6): "f87ea135a3e92c2a", (EXAMPLE, None): "db440f2f4d5ad2ac",
    (bytes(range(256)), 2): "52299d49b84e5307", (bytes(range(256)), None): "6a045f467423b47c",
    (ARABIC, 7): "1046c09616e048e4", (ARABIC, None): "15d2e193adfd6d9b",
    (b"x" * 1000, 4): "ffbb39b2619c2caf", (b"x" * 1000, None): "e9dd5f05743a886f",
    (b"y" * 2331, 1): "df1db71fde4480cf", (b"y" * 2331, None): "df1db71fde4480cf",
}

if __name__ == "__main__":
    unittest.main()
