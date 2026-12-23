"""Phone link with real sockets and TLS: who gets in, what a phone may do, and what it never can."""
import contextlib
import gc
import json
import os
import select
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import unittest
import weakref
from unittest import mock

import phone_here
from helpers import ROOT, SLEEP, OwnFolder, python
from phone_client import Connection, WrongComputer, looks_for, raw, scan, text

from studiolock import (board, page, person, phone, phone_certificate, phone_network, phone_qr, phone_server, phone_session, phone_state, process,
                        report, serving, store, tickets, turns)

HERE = "127.0.0.1"
PHONE_HERE = phone_here.__file__


def free_port():
    """A port that is free for TCP and UDP. (Windows keeps whole ranges for one of them, so they take turns to choose.)"""
    for ways in ((socket.SOCK_STREAM, socket.SOCK_DGRAM), (socket.SOCK_DGRAM, socket.SOCK_STREAM)) * 50:
        with socket.socket(socket.AF_INET, ways[0]) as first, socket.socket(socket.AF_INET, ways[1]) as second:
            first.bind((HERE, 0))
            with contextlib.suppress(OSError):
                second.bind(first.getsockname())
                return first.getsockname()[1]
    raise RuntimeError("no free port")


class Phones(OwnFolder):
    """Phone link in this process, on 127.0.0.1 only: a test opens nothing to the network."""

    def setUp(self):
        super().setUp()
        self.addCleanup(super().tearDown)               # the last of all: servers in this process look into the folder until
        self.addCleanup(shutil.rmtree, phone_state.folder(), True)                                          # they are ended
        self.addCleanup(self.end_background)
        self.port = free_port()
        self.replace(phone_server, "EVERYWHERE", phone_here.EVERYWHERE)
        self.replace(tickets, "RUNNER", phone_here.RUNNER)
        self.replace(process, "start_detached", phone_here.noted)

    def tearDown(self):
        """The rest is in the cleanups, which run after this and in the right order."""
        self.end_pages()

    def replace(self, place, name, value):
        patch = mock.patch.object(place, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def host(self):
        host = phone_server.Host().start()
        self.addCleanup(host.stop)
        return host

    def code(self):
        """A new code, as the phone reads it from the QR code."""
        phone_state.open_code(self.port)
        return self.open_code()

    def open_code(self):
        return scan(phone.code_link(phone_state.load()["pairing"]["id"], report.identity(), ["192.168.1.20"]))

    def add_phone(self):
        """A paired phone, without the way there."""
        code = phone_state.open_code(self.port)
        phone_state.use_code(code)
        paired = phone_state.add_phone(code, "Pixel 8")
        return {"who": "d:" + paired["id"], "key": paired["key"], "c": phone_state.fingerprint(), "id": paired["id"]}

    def reach(self, who, **how):
        """TLS with the computer, and nothing said yet."""
        connection = Connection(self.port, who["c"], **how)
        self.addCleanup(connection.close)
        return connection

    def connect(self, who, **how):
        """A connection that proved who it is."""
        connection = self.reach(who, **how)
        self.assertEqual(connection.prove(who["who"], who["key"]), {"v": 2, "id": 1, "ok": True})
        return connection

    def said_to(self, who, **how):
        """The answer to whoever says it is this one; the connection is closed again."""
        connection = Connection(self.port, who["c"], **how)
        try:
            return connection.prove(who["who"], who["key"])
        finally:
            connection.close()

    def pair(self, name="Pixel 8"):
        """Pair a phone with the running host. Returns what it keeps."""
        connection = self.connect(self.code())
        said = connection.ask("pair", name=name)
        self.assertTrue(said["ok"], said)
        self.assertIsNone(connection.hear())            # then the computer closes the connection
        return {"who": said["who"], "key": raw(said["key"]), "c": said["c"], "id": said["device"]["id"]}

    def paired(self):
        """(the host, a paired phone), with the pairing connection gone."""
        phone_state.open_code(self.port)
        host = self.host()
        self.until(host.is_listening)
        phone = self.pair()
        self.until(lambda: not host.door.callers)
        return host, phone

    def refused(self, who, **how):
        """Does whoever comes with this not get in?"""
        try:
            said = self.said_to(who, **how)
        except OSError:
            return True
        return not (said and said["ok"])

    def end_server(self):
        """End the page's server that a job or `phone pair` started in the background."""
        said = store.read_json(self.path("page.json"))
        if said and said["pid"] != os.getpid():
            process.stop({said["pid"]: said["pid_start"]})

    def end_background(self):
        self.end_server()
        with contextlib.suppress(FileNotFoundError), open(self.path("background.txt")) as file:
            process.stop({int(pid): int(started) for pid, started in map(str.split, file) if started != "None"})

    def is_open(self):
        try:
            socket.create_connection((HERE, self.port), timeout=2).close()
            return True
        except OSError:
            return False


class Off(Phones):
    def test_nothing_is_open_or_written_until_the_person_turns_it_on(self):
        host = self.host()
        time.sleep(1.3)
        self.assertFalse(host.is_listening() or self.is_open() or os.path.lexists(phone_state.folder()))
        self.assertEqual(report.document()["phone"], {"on": False, "phones": 0})
        self.assertEqual(self.sl("phone", "off")[0], 0)
        self.assertFalse(os.path.lexists(phone_state.folder()))

    def test_a_file_nobody_signed_counts_as_off(self):
        phone_state.open_code(self.port)
        signed = store.read_json(phone_state.file_path())
        signed["data"]["devices"] = [{"id": "a" * 32, "name": "x", "paired": None}]
        for kept in (signed, {"data": signed["data"]}, [], "x"):
            store.write_json(phone_state.file_path(), kept)
            state = phone_state.load()
            self.assertEqual((state["on"], state["devices"], state["refused"]), (False, [], True))
        self.assertIn("something else changed", self.sl("phone", "list")[1])
        host = self.host()
        time.sleep(1.3)
        self.assertFalse(host.is_listening())

    @unittest.skipIf(os.name == "nt", "there the folder is in the person's own profile")
    def test_a_folder_others_may_write_in_is_never_used(self):
        phone_state.open_code(self.port)
        os.chmod(phone_state.folder(), 0o777)
        self.assertEqual((phone_state.load()["on"], phone_state.load()["refused"]), (False, True))
        with self.assertRaises(board.BoardError):
            phone_state.open_code(self.port)

    def test_only_a_yes_turns_it_on_and_anyone_turns_it_off(self):
        phone_state.open_code(self.port)
        self.add_phone()
        self.assertEqual(self.sl("phone", "off")[0], 0)
        self.assertEqual(phone_state.load()["on"], False)
        words = {"json": False, "host": None, "port": self.port, "which": None}
        for what in ("on", "pair"):
            asked, said = [], []
            with mock.patch.object(phone_server, "why_not", lambda: None):
                code = phone.command(mock.Mock(what=what, **words), said.append, lambda *given: asked.append(given))
            self.assertEqual((code, len(asked), phone_state.load()["on"], phone_state.load()["pairing"]), (1, 1, False, None))
            if what == "pair":                          # the box and the terminal say the same number
                self.assertIn(str(asked[0][1]), said[0])
                self.assertIn(str(asked[0][1]), person.QUESTIONS["pair"] % asked[0][1])
        self.assertEqual(self.sl("phone", "forget", "pixel 8")[0], 0)
        self.assertEqual(phone_state.load()["devices"], [])
        self.assertEqual(self.sl("phone", "forget", "pixel 8")[0], 1)

    def test_a_computer_without_tls_or_a_certificate_maker_says_so_and_all_else_works(self):
        for missing, name in ((mock.patch.object(phone_server, "ssl", None), "ssl module"),
                              (mock.patch.object(phone_certificate, "maker", lambda: None), "PowerShell|openssl")):
            with missing:
                for what in ("pair", "on", "serve"):
                    said = []
                    self.assertEqual(phone.command(mock.Mock(what=what), said.append, None), 1)
                    self.assertRegex(said[0], "^Phone link needs .*(%s)" % name)
                self.assertEqual(phone.for_page()["why_not"], phone_server.why_not())

    def test_the_rest_works_without_its_files(self):
        """Copied without every file of Phone link, Studio Lock runs, reports and serves its page."""
        there = self.path("copy")
        shutil.copytree(os.path.dirname(phone.__file__), os.path.join(there, "studiolock"),
                        ignore=shutil.ignore_patterns("phone*", "__pycache__"))
        program = os.path.join(there, "studiolock", "__main__.py")
        self.assertEqual(self.sl("run", "--", *python("print('ran')"), program=program), (0, "ran" + os.linesep))
        self.assertEqual(json.loads(self.sl("report", program=program)[1])["phone"], {"on": False, "phones": 0})
        self.assertIn("isn't in this copy", self.sl("phone", "list", program=program)[1])
        self.popen("_page", program=program)
        self.assertTrue(self.until(lambda: os.path.exists(self.path("page.json"))))


class Pairing(Phones):
    def test_turning_it_off_while_the_certificate_is_made_has_the_last_word(self):
        """And nobody waits for the certificate: everything else can change the state meanwhile."""
        def made_while(act):
            begun, goes_on, said = threading.Event(), threading.Event(), []

            def slowly(make=phone_certificate.make):
                begun.set()
                goes_on.wait(20)
                return make()

            def ask():
                try:
                    said.append(phone_state.open_code(self.port))
                except ValueError as error:
                    said.append(str(error))
            with mock.patch.object(phone_certificate, "make", slowly):
                asks = threading.Thread(target=ask)
                asks.start()
                begun.wait(20)
                before = time.monotonic()
                act()
                self.assertLess(time.monotonic() - before, 5)
                goes_on.set()
                asks.join(30)
            return said[0]
        self.assertRegex(made_while(lambda: self.assertEqual(self.sl("phone", "off")[0], 0)), "was turned off")
        self.assertEqual((phone_state.load()["on"], phone_state.certificate()), (False, ""))
        self.assertEqual(made_while(phone_state.load), phone_state.load()["pairing"]["id"])
        self.assertTrue(phone_state.load()["on"])

    def test_a_code_lets_one_phone_in_once(self):
        host, _ = self.paired()
        code = self.code()
        first = self.connect(code)
        self.assertEqual(first.ask("hello")["ops"], ["hello", "pair"])
        second = self.reach(code)                       # the person's own phone, if something else was quicker
        self.assertEqual((second.prove(code["who"], code["key"])["error"], second.hear()), ("code_used", None))
        self.assertEqual(first.ask("report")["error"], "not_paired")
        self.assertIsNone(first.hear())                 # and the code is spent
        self.assertEqual(self.said_to(code)["error"], "code_used")
        self.assertEqual(len(phone_state.load()["devices"]), 1)

    def test_two_at_the_same_moment_are_never_both_let_in(self):
        self.paired()
        for _ in range(5):
            code, said = self.code(), []

            def come():
                connection = self.connect(code)
                said.append(connection.ask("pair", name="x"))
            both = [threading.Thread(target=self.quiet, args=(come,)) for _ in range(2)]
            [one.start() for one in both]
            [one.join() for one in both]
            self.assertEqual(sum(bool(one and one["ok"]) for one in said), 1, said)

    def quiet(self, act):
        with contextlib.suppress(AssertionError, OSError):          # the second one hears about the code instead
            act()

    def test_a_code_that_ran_out_lets_nobody_in_and_turns_it_off_again(self):
        host = self.host()
        self.code()                                     # which makes the certificate
        with mock.patch.object(phone_state, "CODE_SECONDS", 2):
            code = self.code()
        self.assertTrue(phone_state.load()["on"])
        self.until(host.is_listening)
        time.sleep(2)
        self.assertTrue(self.refused(code))
        self.until(lambda: not host.is_listening())
        self.assertEqual((phone_state.load()["on"], phone_state.load()["devices"]), (False, []))

    def test_only_the_newest_code_works_and_a_closed_one_does_not(self):
        self.paired()
        old, new = self.code(), self.code()
        self.assertTrue(self.refused(old))
        phone_state.close_code(new["who"][2:])
        self.assertTrue(self.refused(new))
        self.assertTrue(phone_state.load()["on"])       # a phone is paired, so it stays on

    def test_a_phone_that_used_its_code_in_time_may_finish(self):
        host, _ = self.paired()
        with mock.patch.object(phone_state, "CODE_SECONDS", 2):
            code = self.code()
        connection = self.connect(code)
        self.assertTrue(connection.ask("hello")["ok"])
        time.sleep(2.5)
        self.assertEqual(self.said_to(code)["error"], "not_known")      # but nobody else
        self.assertTrue(connection.ask("pair", name="slow")["ok"])

    def test_sixteen_phones_at_most(self):
        self.paired()
        for _ in range(phone_state.MOST_PHONES - 1):
            self.add_phone()
        self.assertEqual(self.connect(self.code()).ask("pair", name="one more")["error"], "too_many_phones")

    def test_no_secret_is_in_the_file_and_a_name_is_made_fit(self):
        self.paired()
        connection = self.connect(self.code())
        said = connection.ask("pair", name="Pixel\n\x1b[2J token=hunter2secret " + "x" * 100)
        self.assertNotIn("hunter2secret", said["device"]["name"])
        self.assertLessEqual(len(said["device"]["name"]), 40)
        self.assertTrue(said["device"]["name"].isprintable())
        with open(phone_state.file_path()) as file:
            self.assertNotIn(said["key"], file.read())


class Keys(Phones):
    def answer_to(self, who, line):
        """The bytes that come back for this first line, until the computer closes the connection."""
        connection, heard = self.reach(who), b""
        connection.send(line)
        with contextlib.suppress(ConnectionResetError, ConnectionAbortedError):
            for more in iter(lambda: connection.stream.recv(4096), b""):
                heard += more
        return heard

    def test_whatever_is_wrong_the_answer_is_the_same(self):
        host, phone = self.paired()
        gone, late = self.pair("Tablet"), self.code()
        phone_state.forget(gone["id"])
        phone_state.close_code(late["who"][2:])
        key = text(phone["key"])
        right = {"op": "auth", "id": 1, "who": phone["who"], "key": key}
        known = self.answer_to(phone, dict(right, key=text(b"w" * 32)))
        self.assertEqual((json.loads(known)["error"], known.count(b"\n")), ("not_known", 1))
        for wrong in (dict(right, who="d:" + "e" * 32), dict(right, who="p:" + "0" * 16), dict(right, who=phone["id"]),
                      dict(right, who=gone["who"], key=text(gone["key"])), dict(right, who=late["who"], key=text(late["key"])),
                      dict(right, who=None), dict(right, who=[phone["who"]]), dict(right, key=None), dict(right, key=""),
                      dict(right, key="\ud800"), dict(right, key=key + "="), dict(right, op="hello"), {"op": "report", "id": 1}):
            host.door = phone_server.Door()             # or the address would have to wait after ten
            self.assertEqual(self.answer_to(phone, wrong), known, wrong)
        for line in (b"{\n", b"[]\n", b"\xff\n", b"[" * 1000 + b"\n", b" " * 1025 + json.dumps(right).encode() + b"\n",
                     b"x" * 1100):
            host.door = phone_server.Door()
            self.assertEqual(json.loads(self.answer_to(phone, line)), dict(json.loads(known), id=None), line)
        host.door, host._nobody = phone_server.Door(), b"n" * 32             # not even the key that stands in for nobody's
        self.assertEqual(self.answer_to(phone, dict(right, who="d:" + "e" * 32, key=text(b"n" * 32))), known)
        self.assertTrue(self.connect(phone).ask("ping")["ok"])

    def test_and_takes_the_same_time(self):
        host, phone = self.paired()
        caller = phone_server.Caller(mock.Mock(), "10.0.0.1")
        first = {"op": "auth", "who": phone["who"], "key": text(b"w" * 32)}
        ways, took = {"wrong key": first, "nobody": dict(first, who="d:" + "e" * 32), "no key": dict(first, key="")}, {}
        for _ in range(300):
            for name, request in ways.items():
                begun = time.perf_counter()
                self.assertFalse(host._is_known(caller, request))
                took.setdefault(name, []).append(time.perf_counter() - begun)
        middle = {name: 1000 * sorted(times)[150] for name, times in took.items()}
        print("\n  " + ", ".join("%s: %.3f ms" % one for one in middle.items()))
        self.assertLess(max(middle.values()) - min(middle.values()), 0.2 * max(middle.values()))

    def test_no_key_is_ever_written_down(self):
        host, phone = self.paired()
        self.refused(dict(phone, key=b"w" * 32))
        self.connect(phone).ask("report")
        kept = [os.path.join(folder, name) for top in (self.home, phone_state.folder()) for folder, _, names in os.walk(top)
                for name in names if name not in ("person.key", phone_state.CERTIFICATE)]
        self.assertIn(phone_state.file_path(), kept)
        for file_path in kept:
            with open(file_path, "rb") as file:
                found = file.read()
            for secret in (phone["key"], b"w" * 32):
                self.assertFalse(secret in found or text(secret).encode() in found, file_path)

    def test_the_phone_refuses_another_certificate(self):
        host, phone = self.paired()
        with self.assertRaises(WrongComputer):
            self.connect(dict(phone, c=text(b"x" * 32)))

    def test_every_connection_is_fresh_and_strong(self):
        host, phone = self.paired()
        for tls12, version in ((True, "TLSv1.2"), (False, "TLSv1.3" if ssl.HAS_TLSv1_3 else "TLSv1.2")):     # a Mac's own Python
            before = self.connect(phone, tls12=tls12)
            self.assertTrue(before.ask("ping")["ok"])
            self.assertEqual(before.stream.version(), version)
            again = self.reach(phone, tls12=tls12, before=before)
            self.assertFalse(again.stream.session_reused)
            self.assertFalse(before.stream.session and before.stream.session.has_ticket)
        for good in ("ECDHE-ECDSA-AES128-GCM-SHA256", "ECDHE-ECDSA-CHACHA20-POLY1305"):
            self.assertEqual(self.reach(phone, tls12=True, ciphers=good).stream.cipher()[0], good)
        for weak in ("ECDHE-ECDSA-AES128-SHA256", "ECDHE-ECDSA-AES256-SHA"):
            with self.assertRaises(OSError, msg=weak):
                self.reach(phone, tls12=True, ciphers=weak)

    def test_the_next_request_may_come_right_behind_the_proof(self):
        host, phone = self.paired()
        connection = self.reach(phone)
        lines = [{"op": "auth", "id": 1, "who": phone["who"], "key": text(phone["key"])}, {"op": "ping", "id": 2}]
        connection.send("".join(json.dumps(line) + "\n" for line in lines).encode())
        self.assertEqual([connection.hear()["id"], connection.hear()["id"]], [1, 2])

    def test_a_certificate_that_is_gone_damaged_or_another_ends_every_pairing(self):
        host, phone = self.paired()
        file_path = phone_state.file_path(phone_state.CERTIFICATE)
        for bad in (None, phone_state.certificate()[:100], phone_certificate.make()):
            os.remove(file_path) if bad is None else store.write_text(file_path, bad)
            self.assertEqual((phone_state.load()["refused"], phone_state.load()["on"]), (True, False))
            self.until(lambda: not host.is_listening())
            phone_state.turn(False)                     # which makes nothing of it good again
            code = self.code()
            self.assertNotEqual(phone_state.certificate(), bad)
            self.assertNotEqual(code["c"], phone["c"])
            self.assertEqual(phone_state.load()["devices"], [])
            self.until(host.is_listening)
            self.assertTrue(self.refused(dict(phone, c=code["c"])))
            phone = self.pair()

    @contextlib.contextmanager
    def held(self, name):
        """Another program has this file open for itself, as a virus scanner does. (Only Windows knows that.)"""
        if os.name != "nt":
            def read(file_path, *more, read=store.read_text):
                if file_path == phone_state.file_path(name):
                    raise PermissionError(13, "held")
                return read(file_path, *more)
            with mock.patch.object(store, "read_text", read):
                yield
            return
        holds = subprocess.Popen(python(
            "import ctypes, sys; from ctypes import wintypes; opens = ctypes.WinDLL('kernel32').CreateFileW;"
            "opens.restype, opens.argtypes = wintypes.HANDLE, [wintypes.LPCWSTR] + 2 * [wintypes.DWORD] + [ctypes.c_void_p] + "
            "2 * [wintypes.DWORD] + [wintypes.HANDLE];"
            "found = opens(sys.argv[1], 0x80000000, 0, None, 3, 0, None);"
            "print(found not in (None, ctypes.c_void_p(-1).value), flush=True); sys.stdin.read()", phone_state.file_path(name)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        with holds:
            self.assertEqual(holds.stdout.readline().strip(), b"True")
            try:
                yield
            finally:
                holds.stdin.close()

    def test_a_file_that_can_not_be_read_now_ends_no_pairing(self):
        host, mine = self.paired()
        connection, pem = self.connect(mine), phone_state.certificate()
        for name in ("phones.json", "person.key", phone_state.CERTIFICATE):
            with self.held(name):
                for act in (phone_state.load, lambda: phone_state.turn(False), lambda: phone_state.open_code(self.port),
                            lambda: phone_state.forget(mine["id"])):
                    with self.assertRaisesRegex(board.BoardError, "can't be read now", msg=name):
                        act()
                self.assertIn("can't be read now", phone.for_page()["why_not"])
                self.assertEqual(report.document()["phone"], {"on": False, "phones": 0})
                with contextlib.suppress(OSError):      # a phone that comes now hears nothing it could take for "forgotten"
                    self.assertIsNone(self.said_to(mine))
            self.assertEqual((phone_state.load()["on"], phone_state.certificate()), (True, pem), name)
            self.assertTrue(self.connect(mine).ask("ping")["ok"])
        self.assertTrue(connection.ask("ping")["ok"])   # and who was connected still is
        self.assertEqual(host.door._failures, {})

    @unittest.skipUnless(os.name == "nt", "only there one program keeps another out")
    def test_a_file_that_is_held_for_a_moment_is_waited_for(self):
        self.paired()
        with self.held(phone_state.CERTIFICATE):
            turns_off = threading.Thread(target=phone_state.turn, args=(False,))
            turns_off.start()
            time.sleep(0.3)
        turns_off.join(10)
        self.assertEqual((phone_state.load()["on"], len(phone_state.load()["devices"])), (False, 1))

    def test_a_certificate_that_was_there_before_is_never_used(self):
        store.write_text(phone_state.file_path(phone_state.CERTIFICATE), "somebody else's")
        self.paired()

    def test_the_certificate_stays_for_as_long_as_nothing_touches_it(self):
        host, phone = self.paired()
        phone_state.turn(False)
        phone_state.turn(True)
        self.until(host.is_listening)
        self.assertEqual(self.pair("Tablet")["c"], phone["c"])

    def test_a_forgotten_phone_is_told_and_never_comes_back(self):
        host, phone = self.paired()
        other = self.pair("Tablet")
        idle, watching, stays = self.connect(phone), self.connect(phone), self.connect(other)
        etag = watching.ask("report")["etag"]
        for connection in (idle, stays):
            self.assertTrue(connection.ask("ping")["ok"])
        watching.send({"op": "watch", "etag": etag, "seconds": 30})
        time.sleep(0.5)
        self.assertEqual(self.sl("phone", "forget", phone["id"][:8])[0], 0)
        for connection in (idle, watching):
            said = connection.hear(6)
            while said and said.get("changed"):         # the number of phones changed too
                said = connection.hear(6)
            self.assertEqual((said["event"], connection.hear(6)), ("revoked", None))
        self.assertTrue(self.refused(phone))
        self.assertTrue(stays.ask("ping")["ok"])

    def test_a_watch_ends_too_when_the_report_does_not_change(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        with mock.patch.object(host.report, "now", lambda: ("same", {})):
            connection.send({"op": "watch", "etag": "same", "seconds": 30})
            time.sleep(0.5)
            phone_state.forget(phone["id"])
            self.assertEqual(connection.hear(5)["event"], "revoked")

    def test_a_phone_that_never_pauses_hears_it_too(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        phone_state.forget(phone["id"])
        until = time.monotonic() + 5
        while time.monotonic() < until and not select.select([connection.stream], [], [], 0.1)[0]:
            connection.send(b"{")                       # a request that comes a letter at a time
        self.assertEqual(connection.hear(1)["event"], "revoked")

    def test_off_tells_the_phone_closes_the_port_and_keeps_the_pairing(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        self.assertTrue(connection.ask("ping")["ok"])
        self.sl("phone", "off")
        self.assertEqual((connection.hear()["event"], connection.hear()), ("revoked", None))
        self.until(lambda: not self.is_open())
        phone_state.turn(True)
        self.until(host.is_listening)
        self.assertTrue(self.connect(phone).ask("ping")["ok"])

    def test_a_restart_or_a_file_it_can_not_read_never_says_revoked(self):
        """An app that hears "revoked" throws its key away."""
        host, phone = self.paired()
        connection = self.connect(phone)
        self.assertTrue(connection.ask("ping")["ok"])
        with open(phone_state.file_path()) as file:
            good = file.read()
        store.write_text(phone_state.file_path(), "{")
        self.assertIsNone(connection.hear())
        store.write_text(phone_state.file_path(), good)
        self.until(host.is_listening)
        connection = self.connect(phone)
        self.assertTrue(connection.ask("ping")["ok"])
        host.stop()
        self.assertIsNone(connection.hear())
        again = self.host()
        self.until(again.is_listening)
        self.assertTrue(self.connect(phone).ask("ping")["ok"])

    def test_a_new_person_key_ends_every_pairing(self):
        host, phone = self.paired()
        os.remove(phone_state.file_path("person.key"))
        self.until(lambda: not host.is_listening())
        phone_state.open_code(self.port)
        self.until(host.is_listening)
        self.assertTrue(self.refused(phone))


class WhoMayCome(Phones):
    def test_an_address_from_outside_is_closed_before_a_byte_is_read(self):
        host, phone = self.paired()
        host._networks = phone_network._HOME            # 127.0.0.1 is a stranger's address now
        with mock.patch.object(host, "_serve") as served:
            with socket.create_connection((HERE, self.port), timeout=5) as way:
                with contextlib.suppress(ConnectionResetError, ConnectionAbortedError):
                    self.assertEqual(way.recv(1), b"")
            self.assertIsNone(looks_for(self.port, phone["key"]))
            self.assertFalse(served.called)

    def test_connections_held_open_do_not_keep_the_phone_out(self):
        host, phone = self.paired()
        held = [socket.create_connection((HERE, self.port), timeout=5) for _ in range(phone_server.MOST_ARRIVING_EACH + 1)]
        begun = time.monotonic()
        self.assertTrue(self.connect(phone).ask("ping")["ok"])
        self.assertLess(time.monotonic() - begun, 2)
        held[0].settimeout(0.5)
        with contextlib.suppress(ConnectionResetError, ConnectionAbortedError):
            self.assertEqual(held[0].recv(1), b"")      # the oldest made room
        quiet = self.reach(phone)                       # TLS, and then half a line
        quiet.send(b'{"op":')
        time.sleep(phone_server.HANDSHAKE_SECONDS + 1)
        self.assertIsNone(quiet.hear(0.5))
        self.assertEqual(len([one for one in host.door.callers if not one.visiting]), 0)
        self.assertEqual(host.door._failures, {})       # and nobody was refused for being pushed out or silent
        [one.close() for one in held]

    def test_three_seconds_are_for_all_of_it_together(self):
        host, phone = self.paired()
        with socket.create_connection((HERE, self.port), timeout=5) as way:
            begun = time.monotonic()
            time.sleep(2)
            way.sendall(b"\x16")                        # the first byte of a TLS hello, and no more
            with contextlib.suppress(ConnectionResetError, ConnectionAbortedError):
                self.assertEqual(way.recv(1), b"")
            self.assertLess(time.monotonic() - begun, phone_server.HANDSHAKE_SECONDS + 1)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only there 127.x.y.z are many addresses")
    def test_a_crowd_from_many_addresses_does_not_either(self):
        host, phone = self.paired()
        for goes_on in (lambda one: None, self.finish_tls):         # silent, or with TLS done and nothing proved
            self.stand_a_crowd(phone, goes_on)

    def finish_tls(self, one):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
        tls.wrap_socket(one.dup()).detach()

    def stand_a_crowd(self, phone, goes_on):
        stop, held = threading.Event(), []

        def crowd():
            for number in range(10 ** 6):
                if stop.is_set():
                    return
                one = socket.socket()
                one.settimeout(1)
                held.append(one)
                with contextlib.suppress(OSError):
                    one.bind(("127.1.%d.%d" % (number // 250 % 250 + 1, number % 250 + 1), 0))
                    one.connect((HERE, self.port))
                    goes_on(one)
                    while len(held) > 300:
                        held.pop(0).close()
        thread = threading.Thread(target=crowd)
        thread.start()
        try:
            time.sleep(1)
            self.assertEqual([self.refused(phone) for _ in range(5)], [False] * 5)
        finally:
            stop.set()
            thread.join()
            [one.close() for one in held]

    def test_a_network_that_fails_ends_nothing(self):
        host, phone = self.paired()
        real, failed = select.select, []

        def fails(*given):
            if not failed:
                failed.append(1)
                raise OSError("the network is down")
            return real(*given)
        with mock.patch.object(phone_server.select, "select", fails):
            self.until(lambda: failed)
            self.until(host.is_listening)
            self.assertTrue(self.connect(phone).ask("ping")["ok"])
        phone_state.turn(False)
        self.until(lambda: not self.is_open())

    def test_who_makes_room(self):
        door = phone_server.Door()

        def comes(address, since):
            caller = phone_server.Caller(mock.Mock(), address)
            caller.since = since
            return caller, door.let_in(caller)[1]
        phone, _ = comes("10.0.0.1", 1)
        busy = [comes("10.0.0.4", 4 + number)[0] for number in range(2)]
        for number in range(phone_server.MOST_ARRIVING - 3):
            self.assertIsNone(comes("10.0.1.%d" % number, 10 + number)[1])
        self.assertIs(comes("10.9.9.9", 99)[1], busy[0])            # from the busiest address, the oldest
        door.callers = [phone] + [phone_server.Caller(mock.Mock(), "10.0.2.%d" % number)
                                  for number in range(phone_server.MOST_ARRIVING - 1)]
        second, leaves = comes("10.9.9.9", 99)
        self.assertIs(leaves, phone)                                # all alike: the oldest
        door._phones_at["10.0.0.1"] = {"a phone"}                   # but one from where a phone proved itself before stays
        self.assertIs(comes("10.9.9.8", 99)[1], second)
        door._phones_at.clear()                         # the larger part makes room: a crowd that says nothing never pushes
        for spoke in (True, False):                     # out who speaks, nor one that says half a word who has yet to speak
            door.callers = [phone] + door.callers[-phone_server.MOST_ARRIVING + 1:]
            for one in door.callers:
                one.spoke = not spoke
            phone.spoke = spoke
            self.assertIsNot(comes("10.9.9.7", 99)[1], phone)

    def test_sixty_from_one_address_in_ten_seconds(self):
        door = phone_server.Door()

        def comes(address):
            caller = phone_server.Caller(mock.Mock(), address)
            came = door.let_in(caller)[0]
            door.callers.clear()
            return came
        came = [comes("10.0.0.1") for _ in range(phone_server.ARRIVALS_EACH + 5)]
        self.assertEqual(came, [True] * phone_server.ARRIVALS_EACH + [False] * 5)
        self.assertTrue(comes("10.0.0.2"))
        door._phones_at["10.0.0.1"] = {"a phone"}       # one phone proved itself there: it, and all behind that address, may
        self.assertTrue(comes("10.0.0.1"))
        door._phones_at.clear()
        with mock.patch.object(phone_server, "LATELY_SECONDS", 0):
            self.assertTrue(comes("10.0.0.1"))

    def test_no_tls_for_one_that_went_without_a_word(self):
        host, _ = self.paired()
        ours, theirs = socket.socketpair()
        theirs.close()
        with ours, mock.patch.object(ssl, "SSLContext", side_effect=AssertionError("TLS was begun")):
            with self.assertRaises(OSError):
                host._shake_hands(phone_server.Caller(ours, HERE), time.monotonic() + 3)

    def test_four_finished_connections_from_one_address(self):
        host, phone = self.paired()
        for _ in range(phone_server.MOST_VISITING_EACH):
            self.assertTrue(self.connect(phone).ask("ping")["ok"])
        self.assertTrue(self.refused(phone))

    def test_eight_finished_connections_in_all(self):
        door = phone_server.Door()
        came = []
        for number in range(phone_server.MOST_VISITING + 1):
            caller = phone_server.Caller(mock.Mock(), "10.0.0.%d" % number)
            door.let_in(caller)
            came.append(door.settle(caller, "a phone"))
        self.assertEqual(came, [True] * phone_server.MOST_VISITING + [False])

    def test_what_ends_during_the_handshake_gets_no_answer(self):
        host, phone = self.paired()
        real = host.door.settle
        for end in (lambda: phone_state.turn(False), lambda: phone_state.forget(phone["id"])):
            phone_state.turn(True)
            self.until(host.is_listening)

            def ended(caller, phone_id):
                stays = real(caller, phone_id)
                end()
                host._look()
                return stays
            with mock.patch.object(host.door, "settle", ended), mock.patch.object(phone_session, "Visit") as visit:
                self.assertTrue(self.refused(phone))
            self.assertFalse(visit.called)

    def test_no_handshake_can_be_done_again_on_an_open_connection(self):
        """No TLS library here lets a client ask for that, so this looks at what the server is told."""
        host, _ = self.paired()
        made = []
        with mock.patch.object(ssl.SSLContext, "wrap_socket", lambda tls, *given, **how: made.append(tls)):
            self.assertRaises(OSError, host._shake_hands, phone_server.Caller(mock.Mock(), HERE), 0)
        self.assertTrue(made[0].options & getattr(ssl, "OP_NO_RENEGOTIATION", 0) or ssl.OPENSSL_VERSION.startswith("Libre"))

    def test_ipv6_has_a_listener_of_its_own(self):
        """One that took IPv4 too would keep the IPv4 one from its port, or see its callers under other addresses."""
        opened = phone_server._open(socket.AF_INET6, socket.SOCK_STREAM, "::1", self.port)
        if not opened:
            self.skipTest("this computer has no IPv6")
        with opened:
            self.assertEqual(opened.getsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY), 1)

    def test_failed_handshakes_make_an_address_wait(self):
        host, phone = self.paired()
        for _ in range(phone_server.FAILURES):
            self.assertTrue(self.refused(dict(phone, key=b"z" * 32)))
        self.until(lambda: HERE in host.door._refused_until)
        self.assertTrue(self.refused(phone))
        host.door._refused_until[HERE] = time.monotonic()
        self.assertTrue(self.connect(phone).ask("ping")["ok"])

    def test_at_an_address_two_phones_share_only_the_one_that_fails_waits(self):
        host, phone = self.paired()
        tablet = self.pair("Tablet")
        for who in (phone, tablet):
            self.assertTrue(self.connect(who).ask("ping")["ok"])
        for _ in range(phone_server.FAILURES):
            self.assertTrue(self.refused(dict(tablet, key=b"z" * 32)))
        self.until(lambda: (HERE, tablet["who"]) in host.door._refused_until)
        self.assertTrue(self.connect(phone).ask("ping")["ok"])
        self.assertTrue(self.refused(tablet))

    def test_an_address_that_waits_is_let_in_once_a_second_phone_shares_it(self):
        door = phone_server.Door()
        door._refused_until["10.0.0.1"] = time.monotonic() + 60
        self.assertFalse(door.let_in(phone_server.Caller(mock.Mock(), "10.0.0.1"))[0])
        door._phones_at["10.0.0.1"] = {"a", "b"}
        self.assertTrue(door.let_in(phone_server.Caller(mock.Mock(), "10.0.0.1"))[0])

    def test_a_connection_that_ended_leaves_nothing_in_memory(self):
        """Not even until Python's collector comes by: a crowd would fill the memory first."""
        host, phone = self.paired()
        seen, made = [], phone_server.Caller

        def caller(*given):
            one = made(*given)
            seen.append(weakref.ref(one))
            return one
        self.replace(phone_server, "Caller", caller)
        gc.disable()
        self.addCleanup(gc.enable)
        for key in (phone["key"], b"z" * 32):
            self.refused(dict(phone, key=key))
        with socket.create_connection((HERE, self.port), timeout=5) as way:
            way.sendall(b"GET / HTTP/1.1\r\n\r\n")
        self.assertTrue(self.until(lambda: len(seen) == 3 and not any(one() for one in seen)))

    def test_what_it_remembers_has_an_end(self):
        door = phone_server.Door()
        for number in range(phone_server.REMEMBERED + 50):
            caller = phone_server.Caller(mock.Mock(), "10.1.%d.%d" % (number // 250, number % 250))
            caller.named, door.callers = "x", [caller]
            for _ in range(phone_server.FAILURES):
                door.failed(caller)
        self.assertEqual((len(door._failures), len(door._refused_until)), (phone_server.REMEMBERED,) * 2)

    def test_a_phone_finds_the_computer_and_nobody_else_hears_anything(self):
        host, phone = self.paired()
        nonce = os.urandom(16)
        self.assertEqual(looks_for(self.port, phone["key"], nonce=nonce), self.port)
        self.assertIsNone(looks_for(self.port, phone["key"], nonce=nonce))          # the same probe again
        self.assertIsNone(looks_for(self.port, b"y" * 32))
        for probe in (b"hello?", b"SLD1" + bytes(48), b"SLD1" + bytes(49), b""):
            self.assertIsNone(looks_for(self.port, phone["key"], probe=probe or b"\0", seconds=0.5))
        host._finder = phone_server.Finder()
        answers = [looks_for(self.port, phone["key"], seconds=0.5) for _ in range(phone_server.PROBES_EACH + 3)]
        self.assertEqual(answers, [self.port] * phone_server.PROBES_EACH + [None] * 3)
        for most, left in (("PROBES_CHECKED", 2), ("PROBES_ANSWERED", 2)):      # from everyone together
            host._finder = phone_server.Finder()
            with mock.patch.object(phone_server, most, left):
                self.assertEqual([looks_for(self.port, phone["key"], seconds=0.5) for _ in range(3)], [self.port] * 2 + [None])
        host._finder = phone_server.Finder()
        code = self.code()                              # a code's secret finds nothing
        self.until(lambda: code["who"] in host._keys)
        self.assertIsNone(looks_for(self.port, code["key"], seconds=0.5))


class Messages(Phones):
    def test_garbage_gets_an_answer_and_the_connection_goes_on(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        for line in (b"[" * 5000 + b"\n", b"{\n", b"\xff\xfe\n", b"\n", b"[]\n", b'"x"\n', b"{}\n", b'{"op":5}\n', b"NaN\n"):
            connection.send(line)
            said = connection.hear()
            self.assertEqual((said["ok"], said["error"]), (False, "bad_request"), line)
        for op in ("priority", "say_revoked", "answer", "run", "__init__", "pair"):
            self.assertEqual(connection.ask(op)["error"], "unknown_op")

    def test_ids_come_back_only_when_they_are_sane(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        for number, back in ((7, 7), ("abc", "abc"), (-2 ** 53, -2 ** 53), ("x" * 65, None), (2 ** 60, None), (True, None),
                             ([1], None), (1.5, None)):
            connection.send({"op": "ping", "id": number})
            self.assertEqual(connection.hear()["id"], back)

    def test_a_line_in_pieces_is_one_and_a_line_too_long_ends_it(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        for piece in (b'{"op":"pi', b'ng","id":1}', b'\n{"op":"ping","id":2}\n'):
            connection.send(piece)
            time.sleep(0.6)
        self.assertEqual([connection.hear()["id"], connection.hear()["id"]], [1, 2])
        for end in (b"", b"\n"):
            connection = self.connect(phone)
            connection.send(b"x" * (phone_session.LONGEST_REQUEST + 5000) + end)
            self.assertEqual((connection.hear()["error"], connection.hear()), ("too_large", None))

    def test_a_phone_that_does_not_read_is_not_waited_for(self):
        begun, (ours, theirs) = time.monotonic(), socket.socketpair()
        with ours, theirs, mock.patch.object(phone_session, "SEND_SECONDS", 0.3), self.assertRaises(socket.timeout):
            for _ in range(1000):                       # Windows takes in a lot before it says that nobody reads
                phone_session.Line(ours, lambda: True).send({"id": 1, "report": {"text": "x" * 1000000}})
        self.assertLess(time.monotonic() - begun, 2)

    def test_a_silent_phone_is_seen_out(self):
        host, phone = self.paired()
        with mock.patch.object(phone_session, "IDLE_SECONDS", 1):
            connection = self.connect(phone)
            connection.send(b'{"op":')                  # half a request is silence too
            self.assertIsNone(connection.hear(6))

    def test_too_many_requests_are_slowed(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        said = [connection.ask("ping").get("error") for _ in range(phone_session.AT_ONCE + 5)]
        self.assertEqual(said[:phone_session.AT_ONCE], [None] * phone_session.AT_ONCE)
        self.assertIn("slow_down", said)

    def test_a_phone_that_never_pauses_is_answered_twice_a_second(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        connection.send(b"\n" * 5000)
        heard, until = 0, time.monotonic() + 3
        while time.monotonic() < until:
            with contextlib.suppress(socket.timeout):
                heard += bool(connection.hear(0.5))
        self.assertLess(heard, phone_session.AT_ONCE + 12)

    def test_an_answer_is_never_over_a_megabyte(self):
        big = {"schema": 1, "waiting": [{"name": str(number), "job": "x" * 200} for number in range(9000)], "running": ["one"]}
        said = {"v": 1, "id": 7, "ok": True, "report": big}
        line = phone_session.packed(said)
        self.assertLessEqual(len(line), 2 ** 20)
        cut = json.loads(line)["report"]
        self.assertEqual((cut["cut"], cut["running"], cut["waiting"][0]["name"]), (["waiting"], ["one"], "0"))
        self.assertEqual(len(big["waiting"]), 9000)
        said["report"] = {"machine": "x" * 2 ** 20}
        self.assertEqual(json.loads(phone_session.packed(said))["error"], "too_large")
        self.assertNotIn(b"cut", phone_session.packed({"id": 1, "report": {"waiting": []}}))


class WhatAPhoneMayDo(Phones):
    def wait_in_line(self, *names):
        self.popen("run", "device", "--job", "holder", "--", *python(SLEEP, 60))
        self.until(lambda: self.board()["holds"])
        for name in names:
            self.popen("run", "device", "--job", name, "--wait", 5, "--", *python("pass"))
            self.until(lambda: any(ask["job"] == name for ask in self.board()["queue"]))

    def test_from_the_code_to_a_moved_job(self):
        """The whole way of a phone, by a client that knows only PHONE-LINK.md."""
        self.wait_in_line("one", "two")
        phone_state.open_code(self.port)
        self.until(self.host().is_listening)
        code = self.code()
        said = self.connect(code).ask("pair", name="Pixel 8")
        self.assertEqual(set(said), {"v", "id", "ok", "device", "who", "key", "machine", "port", "c"})
        self.assertRegex(said["who"], "^d:[0-9a-f]{32}$")
        self.assertEqual((said["machine"]["id"], said["port"]), (code["machine"], self.port))
        connection = self.connect(dict(said, key=raw(said["key"])))
        hello = connection.ask("hello")
        self.assertEqual((hello["protocol"], hello["device"]), (2, said["device"]))
        self.assertEqual(hello["ops"], ["hello", "ping", "report", "watch", "mode", "reorder"])
        answer = connection.ask("report")
        self.assertRegex(answer["etag"], "^[0-9a-f]{16}$")
        now = answer["report"]
        self.assertEqual((now["schema"], now["machine"]["id"], now["phone"]), (1, code["machine"], {"on": True, "phones": 1}))
        one, two = (job["name"] for job in now["waiting"])
        self.assertEqual(connection.ask("reorder", move=two, before=one), {"v": 2, "id": 4, "ok": True})
        self.assertEqual([job["name"] for job in connection.ask("report")["report"]["waiting"]], [two, one])
        self.assertEqual(connection.ask("reorder", move="gone", before=one)["error"], "not_waiting")
        for wrong in ({"move": one}, {"move": one, "before": one}, {"move": [1], "before": one}):
            self.assertEqual(connection.ask("reorder", **wrong)["error"], "bad_request")
        mode = connection.ask("mode", mode="using")["mode"]
        self.assertEqual((set(mode), mode["mode"]), ({"mode", "set", "until", "by"}, "using"))
        self.assertEqual((person.switch()["mode"], person.turned_by()), ("using", "phone: Pixel 8"))
        self.assertIn("using, turned by phone: Pixel 8.", self.sl("mode")[1])
        self.assertEqual(self.history("mode")[-1]["by"], "phone: Pixel 8")
        self.assertNotIn("Pixel", self.sl("report")[1])             # the report never names a phone
        person.turn("paused", None, None)
        self.assertEqual(person.turned_by(), "the person")

    def test_a_phone_gives_agents_no_room(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        with mock.patch.object(person, "says_yes", side_effect=AssertionError("a phone made a box open")):
            self.assertEqual(connection.ask("mode", mode="paused")["mode"]["mode"], "paused")
            for mode in ("using", "normal"):
                said = connection.ask("mode", mode=mode)
                self.assertEqual((said["error"], said["how"]), ("loosen", "studio_lock mode " + mode))
            for mode in ("glass", None, ["paused"], "PAUSED"):
                self.assertEqual(connection.ask("mode", mode=mode)["error"], "bad_request")
            self.assertIsNone(report.document()["lockdown"])
            self.assertEqual(connection.ask("mode", mode="paused", until="2020-01-01", hours=0.001)["mode"]["until"], None)
            self.assertEqual(person.switch()["mode"], "paused")
            person.break_glass()                        # said in the report as the full version says it
            self.assertLess(store.seconds_since(report.document()["lockdown"]["since"]), 10)
            self.assertEqual(connection.ask("mode", mode="using")["error"], "lockdown")
            self.assertEqual(connection.ask("mode", mode="normal")["error"], "lockdown")
            self.assertTrue(connection.ask("mode", mode="paused")["ok"])
            self.assertEqual(person.switch()["mode"], "glass")

    def test_watch_waits_for_something_new(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        etag = connection.ask("report")["etag"]
        begun = time.monotonic()
        self.assertEqual(connection.ask("watch", etag=etag, seconds=1)["changed"], False)
        self.assertLess(time.monotonic() - begun, 8)
        connection.send({"op": "watch", "etag": etag, "seconds": 30})
        person.set_switch("using")
        said = connection.hear(10)
        self.assertEqual((said["changed"], said["report"]["mode"]["mode"]), (True, "using"))
        for seconds in ("x", None, -5, float("nan")):   # none of these waits for ever or ends the connection
            self.assertIn("etag", connection.ask("watch", etag="other", seconds=seconds))

    def test_what_is_used_right_now_is_no_news(self):
        seen = dict(report.document(), running=[{"job": "x", "minutes": 1.0, "memory_now_gb": 1.0}],
                    waiting=[{"job": "y", "why": "it needs 3.0 GB and 2.1 GB is free"}])
        with mock.patch.object(phone_session, "REPORT_SECONDS", 0), \
                mock.patch.object(report, "document", lambda: json.loads(json.dumps(seen))):
            made = phone_session.Report()
            etag = made.now()[0]
            seen["running"][0]["memory_now_gb"], seen["live"], seen["time"] = 2.0, {}, "later"
            self.assertEqual((made.now()[0], made.now()[1]["running"][0]["memory_now_gb"]), (etag, 2.0))
            seen["waiting"][0]["why"], seen["graphics"] = "it needs 3.0 GB and 2.4 GB is free", {"free_gb": 7.0}
            self.assertEqual((made.now()[0], made.now()[1]["waiting"][0]["why"][-14:]), (etag, "2.4 GB is free"))
            seen["waiting"][0]["why"] = "the person paused new jobs"
            self.assertNotEqual(made.now()[0], etag)
            etag = made.now()[0]
            seen["running"][0]["minutes"] = 2.0
            self.assertNotEqual(made.now()[0], etag)

    def test_no_secret_goes_to_a_phone(self):
        """Also one that another version, or an agent by hand, wrote on the board."""
        host, phone = self.paired()
        with board.locked():
            now = board.load()
            now["holds"].append(dict(board.identity(os.getpid()), id="h1", owner="web --token hunter2secret", type="other",
                                     job="deploy ghp_abcdefghijklmnopqrstuvwx1234", started=store.now_text(),
                                     resources=["Authorization: hunter2secret"]))
            now["down"]["password=hunter2secret"] = {"why": "https://me:hunter2secret@host/x"}
            board.save(now)
        store.add_history("released", owner="api_key=hunter2secret", outcome="ok")
        text = json.dumps(self.connect(phone).ask("report")["report"])
        self.assertIn("deploy ***", text)
        for part in ("hunter2secret", "ghp_", phone["id"], phone["id"][:8], "Pixel"):
            self.assertNotIn(part, text)

    def test_a_busy_or_damaged_board_is_said_and_the_connection_goes_on(self):
        host, phone = self.paired()
        connection = self.connect(phone)
        with mock.patch.object(turns, "move", side_effect=board.BoardError("busy")):
            self.assertEqual(connection.ask("reorder", move="a", before="b")["error"], "busy")
        with mock.patch.object(report, "document", side_effect=board.BoardError("damaged")):
            self.assertEqual(connection.ask("report")["error"], "busy")
        self.assertTrue(connection.ask("report")["ok"])


class Shown(Phones):
    """Pairing from the page and from a terminal, the way the person does it."""

    def setUp(self):
        super().setUp()
        self.answer, self.boxes = True, []
        self.replace(person, "says_yes", lambda question: self.boxes.append(question) or self.answer)
        self.replace(phone_state, "PORT", self.port)
        self.replace(phone_state, "_OFF", dict(phone_state._OFF, port=self.port))

    def open_page(self):
        thread = self.serve_page()
        said = self.until(lambda: store.read_json(self.path("page.json")))
        here = "%s:%d" % (HERE, said["port"])

        def ask(body=None):
            import http.client
            way = http.client.HTTPConnection(HERE, said["port"], timeout=30)
            way.request("POST" if body else "GET", "/act" if body else "/status", json.dumps(body) if body else None,
                        {"Host": here, "Origin": "http://" + here, "X-Studio-Lock-Key": said["key"]})
            answer = way.getresponse()
            text = answer.read()
            way.close()
            return answer.status, json.loads(text)
        return ask, thread

    def test_the_page_pairs_shows_and_forgets_a_phone(self):
        ask, _ = self.open_page()
        self.assertEqual((ask()[1]["phone_link"]["on"], self.is_open()), (False, False))
        for body in ({"what": "pair"}, {"what": "pair", "number": "7"}, {"what": "pair", "number": True}, {"what": "x"}, {}):
            self.assertGreaterEqual(ask(dict(body, do="phone"))[0], 400)
        self.assertEqual(self.boxes, [])
        self.answer = False
        self.replace(page, "QUIET_AFTER_NO_SECONDS", 0)
        self.assertEqual(ask({"do": "phone", "what": "pair", "number": 4821})[0], 403)
        self.assertFalse(phone_state.load()["on"])
        self.assertIn("4821", self.boxes[0])
        self.answer = True
        code, said = ask({"do": "phone", "what": "pair", "number": 4821})
        self.assertEqual(code, 200, said)
        opened, code = phone_state.load()["pairing"], self.open_code()
        now = ask()[1]["phone_link"]
        self.assertEqual((now["on"], now["open_code"], said["code"]), (True, opened["id"], opened["id"]))
        self.assertNotIn(phone_state.as_text(code["key"]), json.dumps(ask()[1]))      # only who asked has it
        self.until(self.is_open)
        phone_id = self.connect(code).ask("pair", name="Pixel 8")["device"]["id"]
        now = ask()[1]["phone_link"]
        self.assertEqual((now["open_code"], [one["name"] for one in now["phones"]]), (None, ["Pixel 8"]))
        self.assertEqual(ask({"do": "phone", "what": "forget", "phone": phone_id})[0], 200)
        self.assertEqual((phone_state.load()["on"], phone_state.load()["devices"]), (False, []))
        self.until(lambda: not self.is_open())

    def test_a_yes_to_another_programs_box_gives_nobody_a_code(self):
        """The person clicks "Pair a phone" while a box that another program asked for is open."""
        shown, click, said = threading.Event(), threading.Event(), []

        def box(question):
            shown.set()
            return click.wait(20)
        ask, _ = self.open_page()
        with mock.patch.object(person, "says_yes", box):
            other = threading.Thread(target=lambda: said.append(ask({"do": "phone", "what": "pair", "number": 1111})))
            other.start()
            self.assertTrue(shown.wait(10))
            code, answer = ask({"do": "phone", "what": "pair", "number": 4821})
            self.assertEqual((code, answer["error"]), (409, "Another program is asking. Click No in its box, then try again"))
            click.set()
            other.join(10)
        self.assertEqual((said[0][0], phone_state.load()["on"]), (409, False))
        self.assertEqual(ask({"do": "phone", "what": "pair", "number": 4821})[0], 200)      # and then at once

    def test_a_page_that_closes_ends_its_code_but_not_a_phone_that_uses_it(self):
        ask, _ = self.open_page()
        close = lambda code: ask({"do": "phone", "what": "close", "code": code})        # noqa: E731
        first, second = (ask({"do": "phone", "what": "pair", "number": 4821})[1]["code"] for _ in range(2))
        close(first)
        self.assertEqual(phone_state.load()["pairing"]["id"], second)
        phone_state.use_code(second)
        close(second)
        self.assertTrue(phone_state.add_phone(second, "Pixel 8"))
        third = ask({"do": "phone", "what": "pair", "number": 4821})[1]["code"]
        close(third)
        self.assertIsNone(phone_state.load()["pairing"])

    def test_a_no_to_turn_on_changes_nothing(self):
        self.add_phone()
        phone_state.turn(False)
        ask, _ = self.open_page()
        self.answer = False
        self.assertEqual(ask({"do": "phone", "what": "on"})[0], 403)
        self.assertEqual((self.boxes, phone_state.load()["on"]), ([person.QUESTIONS["phone_on"]], False))

    def test_the_server_stays_while_a_phone_is_paired_and_ends_after_that(self):
        phone_state.open_code(self.port)
        phone = self.add_phone()
        ask, thread = self.open_page()
        self.until(self.is_open)
        self.replace(page, "CLOSES_AFTER_SECONDS", 0)
        connection = self.connect(phone)
        self.assertTrue(connection.ask("ping")["ok"])
        connection.close()                              # the phone falls asleep
        thread.join(7)
        self.assertTrue(thread.is_alive() and self.connect(phone).ask("ping")["ok"])
        phone_state.forget(phone["id"])
        thread.join(15)
        self.assertFalse(thread.is_alive() or self.is_open() or os.path.exists(self.path("page.json")))

    def test_the_terminal_shows_a_code_and_says_who_paired(self):
        said, printed = [], []
        options = mock.Mock(what="pair", port=self.port, host=["192.168.1.9"], json=False)
        with mock.patch.object(phone.signal, "signal"), \
                mock.patch.object(phone_qr, "text", lambda squares: "%d squares" % len(squares)), \
                mock.patch.object(phone, "print", lambda *words, **more: printed.append(words[0]), create=True):
            thread = threading.Thread(target=lambda: said.append(phone.command(options, said.append, lambda *given: True)))
            thread.start()
            self.until(self.is_open)
            known = self.connect(self.open_code()).ask("pair", name="Pixel")
            thread.join(15)
        self.assertIsNone(said[-1])
        self.assertIn("Paired: Pixel, just now", said[-2])
        self.assertIn("192.168.1.9", printed[0])
        self.assertEqual((phone_state.load()["on"], phone_state.load()["pairing"]), (True, None))
        self.assertTrue(self.connect(dict(known, key=raw(known["key"]))).ask("ping")["ok"])

    def test_serve_runs_as_a_program_of_its_own(self):
        phone_state.open_code(self.port)
        phone = self.add_phone()
        child = self.popen("phone", "serve", program=PHONE_HERE)
        self.until(self.is_open)
        self.assertTrue(self.connect(phone).ask("ping")["ok"])
        phone_state.turn(False)
        self.until(lambda: not self.is_open())
        self.assertIsNone(child.poll())
        self.assertEqual(self.sl("phone", "serve")[0], 1)           # off: nobody to answer



class AlwaysThere(Phones):
    """A paired phone finds the computer whenever it is on, with nothing to start or keep open."""

    def job(self, *words, **env):
        """Run a job that does nothing; what it starts in the background stays on 127.0.0.1."""
        self.assertEqual(self.sl(*words or ("run",), "--", *python("pass"), program=PHONE_HERE, **env)[0], 0)

    def test_after_a_restart_the_first_job_brings_it_back(self):
        paired = self.add_phone()
        gone = subprocess.Popen(python("pass"))
        gone.wait()
        store.write_json(self.path("page.json"), {"pid": gone.pid, "pid_start": 1, "key": "x", "root": ROOT})
        for words in (("run",), ("start",)):            # what an earlier start-up left names a process that is gone
            self.job(*words)
            self.until(self.is_open)
            self.assertTrue(self.connect(paired).ask("ping")["ok"])
            before = serving.running()
            self.job(*words)
            time.sleep(1)
            self.assertEqual(serving.running(), before)     # there already: no second one
            self.end_server()
            self.until(lambda: not serving.running() and not self.is_open())

    def test_a_job_that_waits_brings_it_back_too(self):
        self.add_phone()
        person.set_switch("paused")
        waits = self.popen("run", "--wait", 1, "--", *python("pass"), program=PHONE_HERE)
        self.until(self.is_open)
        self.assertIsNone(waits.poll())

    def test_no_job_starts_it_without_a_paired_phone(self):
        def nothing():
            self.job()
            time.sleep(1)
            self.assertFalse(os.path.exists(self.path("page.json")))
        nothing()
        paired = self.add_phone()
        phone_state.turn(False)
        nothing()
        phone_state.turn(True)
        phone_state.forget(paired["id"])
        nothing()

    def test_none_from_inside_a_job_or_a_sandbox_or_where_it_would_not_help(self):
        self.add_phone()
        started = []
        self.replace(serving, "start", lambda: started.append(1))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_JOB": "x"}):
            serving.keep_for_phones()
        with mock.patch.object(store, "create", side_effect=PermissionError("a sandbox")):
            serving.keep_for_phones()
        self.assertEqual(started, [])
        with mock.patch.object(store, "remove"):        # what a try left behind stands in nobody's way
            phone_state.may_write()
            self.assertTrue(phone_state.may_write())
        serving.keep_for_phones()
        self.assertEqual(started, [1])
        store.write_json(self.path("page.json"), dict(board.identity(os.getpid()), root=serving.ROOT))
        serving.keep_for_phones()                       # there is one now
        self.assertEqual(started, [1])

    def test_trouble_there_never_reaches_the_job(self):
        self.add_phone()
        for broken in ("running", "start"):
            with mock.patch.object(serving, broken, side_effect=RuntimeError("broken")):
                serving.keep_for_phones()
        store.write_text(phone_state.file_path(), "{")
        begun = time.monotonic()
        serving.keep_for_phones()
        self.assertLess(time.monotonic() - begun, 0.1)  # a job doesn't wait for a file to become whole

    def test_it_costs_a_job_next_to_nothing(self):
        def took():
            begun = time.perf_counter()
            for _ in range(50):
                serving.keep_for_phones()
            return 1000 * (time.perf_counter() - begun) / 50
        without = took()
        self.add_phone()
        store.write_json(self.path("page.json"), dict(board.identity(os.getpid()), root=serving.ROOT))
        with_one = took()
        print("\n  the look costs a job %.2f ms, with a phone paired %.2f ms" % (without, with_one))
        self.assertLess(max(without, with_one), 10)

    def test_one_that_can_show_a_question_takes_the_place_of_one_that_can_not(self):
        """A job in a remote shell may have started the server; then the person opens the page."""
        with mock.patch.object(person, "has_screen", lambda: False):
            old = self.serve_page()
            first = self.until(serving.running)
            self.assertIn(":%d/" % first["port"], page.address())           # nobody there to ask: it will do
            self.assertFalse(self.until(serving.running)["screen"])
        with mock.patch.object(person, "has_screen", lambda: True):
            self.serve_page()                           # (what page.address() starts, in this process)
            address = page.address()
            now = serving.running(on_screen=True)
        self.assertIn(":%d/#%s" % (now["port"], now["key"]), address)
        self.assertNotEqual(now["key"], first["key"])
        old.join(10)
        self.assertFalse(old.is_alive())

    def test_the_server_of_a_version_that_names_none_counts_as_replaced(self):
        store.write_json(self.path("page.json"), dict(board.identity(os.getpid()), port=1, key="beta.3's"))
        self.assertIsNone(serving.running())

    def test_a_server_whose_file_is_gone_ends(self):
        server = self.serve_page()
        self.until(serving.running)
        os.remove(self.path("page.json"))
        server.join(10)
        self.assertFalse(server.is_alive())

    def test_a_new_version_takes_over_and_nothing_old_goes_on_listening(self):
        """With the real door: versions/current.txt changes while the old version's server answers phones."""
        self.add_phone()
        shared = self.path("shared")
        for name in ("4.1", "4.2"):
            there = os.path.join(shared, "versions", name, "studiolock")
            shutil.copytree(os.path.join(ROOT, "studiolock"), there, ignore=shutil.ignore_patterns("__pycache__"))
            with open(os.path.join(there, "phone_server.py"), "a") as file:         # a test opens nothing to the network
                file.write('\nEVERYWHERE = ((socket.AF_INET, "127.0.0.1"),)\n')
        door, chosen = os.path.join(shared, "studio_lock.py"), os.path.join(shared, "versions", "current.txt")
        shutil.copyfile(os.path.join(ROOT, "studio_lock.py"), door)

        def job(version):
            store.write_text(chosen, version + "\n")
            self.assertEqual(self.sl("run", "--", *python("pass"), program=door)[0], 0)
        job("4.1")
        old = self.until(lambda: store.read_json(self.path("page.json")))
        self.until(self.is_open)
        self.assertEqual(os.path.basename(old["root"]), "4.1")
        store.write_text(chosen, "4.2\n")               # it ends by itself, before any job
        self.until(lambda: not process.is_running(old["pid"], old["pid_start"]), 12)
        self.assertFalse(self.is_open() or os.path.exists(self.path("page.json")))
        job("4.2")
        new = self.until(lambda: store.read_json(self.path("page.json")))
        self.assertEqual(os.path.basename(new["root"]), "4.2")
        self.until(self.is_open)
        job("4.1")                                      # and back at once, with a job right after the change
        self.until(lambda: os.path.basename((store.read_json(self.path("page.json")) or {}).get("root", "")) == "4.1")
        self.until(lambda: not process.is_running(new["pid"], new["pid_start"]), 12)
        self.until(self.is_open)


if __name__ == "__main__":
    unittest.main()
