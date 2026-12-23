"""Phone link with real sockets and TLS: who gets in, what a phone may do, and what it never can."""
import contextlib
import gc
import json
import os
import select
import shutil
import socket
import ssl
import sys
import threading
import time
import unittest
import weakref
from unittest import mock

from helpers import SLEEP, OwnFolder, python
from phone_client import Connection, hello_without_key_exchange, looks_for, raw, scan

from studiolock import (board, page, person, phone, phone_network, phone_qr, phone_server, phone_session, phone_state, report,
                        store, turns)

NEEDS_PSK = unittest.skipIf(phone_server.why_not(), "Phone link needs Python 3.13 with TLS-PSK")
HERE = "127.0.0.1"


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
        self.addCleanup(shutil.rmtree, phone_state.folder(), True)
        self.port = free_port()
        self.replace(phone_server, "EVERYWHERE", ((socket.AF_INET, HERE),))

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
        return scan(phone_state.code_link(phone_state.load()["pairing"]["id"], report.identity(), ["192.168.1.20"]))

    def add_phone(self):
        """A paired phone, without the way there."""
        code = phone_state.open_code(self.port)
        phone_state.use_code(code)
        return phone_state.add_phone(code, "Pixel 8")

    def connect(self, who, **how):
        connection = Connection(self.port, who["identity"], who["key"], **how)
        self.addCleanup(connection.close)
        return connection

    def pair(self, name="Pixel 8"):
        """Pair a phone with the running host. Returns its {"identity", "key"}."""
        connection = self.connect(self.code())
        said = connection.ask("pair", name=name)
        self.assertTrue(said["ok"], said)
        self.assertIsNone(connection.hear())            # then the computer closes the connection
        return {"identity": said["identity"], "key": raw(said["key"]), "id": said["device"]["id"]}

    def paired(self):
        """(the host, a paired phone), with the pairing connection gone."""
        phone_state.open_code(self.port)
        host = self.host()
        self.until(host.is_listening)
        phone = self.pair()
        self.until(lambda: not host.door.callers)
        return host, phone

    def refused(self, who, **how):
        """Is there no answer for whoever comes with this?"""
        try:
            connection = Connection(self.port, who["identity"], who["key"], **how)
        except OSError:
            return True
        try:
            return connection.ask("ping") is None
        except OSError:
            return True
        finally:
            connection.close()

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

    def test_an_older_python_says_so_in_a_sentence_and_all_else_works(self):
        with mock.patch.object(ssl, "HAS_PSK", False, create=True):
            self.assertIn("Python 3.13", phone_server.why_not())
            self.assertIsNone(phone.start_host())
            for what in ("pair", "on", "serve"):
                said = []
                self.assertEqual(phone.command(mock.Mock(what=what), said.append, None), 1)
                self.assertIn("Phone link needs Python 3.13 or newer", said[0])
        if sys.version_info < (3, 13):
            self.assertIn("Python 3.13", self.sl("phone", "serve")[1])
        self.assertEqual(self.sl("phone", "list")[0], 0)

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


@NEEDS_PSK
class Pairing(Phones):
    def test_a_code_lets_one_phone_in_once(self):
        host, _ = self.paired()
        code = self.code()
        first = self.connect(code)
        self.assertEqual(first.ask("hello")["ops"], ["hello", "pair"])
        second = self.connect(code)                     # the person's own phone, if something else was quicker
        self.assertEqual((second.hear()["error"], second.hear()), ("code_used", None))
        self.assertEqual(first.ask("report")["error"], "not_paired")
        self.assertIsNone(first.hear())                 # and the code is spent
        self.assertEqual(self.connect(code).hear()["error"], "code_used")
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
        with mock.patch.object(phone_state, "CODE_SECONDS", 2):
            code = self.code()
        self.assertTrue(phone_state.load()["on"])
        self.until(host.is_listening)
        time.sleep(2)
        with self.assertRaises(OSError):                # not even the handshake
            self.connect(code)
        self.until(lambda: not host.is_listening())
        self.assertEqual((phone_state.load()["on"], phone_state.load()["devices"]), (False, []))

    def test_only_the_newest_code_works_and_a_closed_one_does_not(self):
        self.paired()
        old, new = self.code(), self.code()
        self.assertTrue(self.refused(old))
        phone_state.close_code(new["identity"][7:])
        self.assertTrue(self.refused(new))
        self.assertTrue(phone_state.load()["on"])       # a phone is paired, so it stays on

    def test_a_phone_that_used_its_code_in_time_may_finish(self):
        host, _ = self.paired()
        with mock.patch.object(phone_state, "CODE_SECONDS", 2):
            code = self.code()
        connection = self.connect(code)
        self.assertTrue(connection.ask("hello")["ok"])
        time.sleep(2.5)
        with self.assertRaises(OSError):                # but nobody else
            self.connect(code)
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


@NEEDS_PSK
class Keys(Phones):
    def why(self, identity, key, tls12=False):
        try:
            Connection(self.port, identity, key, tls12).close()
        except ssl.SSLError as error:
            return error.reason
        return "it got in"

    def test_a_stranger_fails_exactly_as_a_wrong_key_does(self):
        host, phone = self.paired()
        for tls12 in (False, True):
            wrong = self.why(phone["identity"], b"w" * 32, tls12)
            self.assertNotEqual(wrong, "it got in")
            for name in ("slp1:d:" + "e" * 32, "slp1:p:" + "0" * 16, "nobody"):
                self.assertEqual(self.why(name, phone["key"], tls12), wrong, (name, tls12))
        self.assertTrue(self.connect(phone).ask("ping")["ok"])

    def test_every_key_exchange_is_fresh(self):
        host, phone = self.paired()
        for tls12, version in ((True, "TLSv1.2"), (False, "TLSv1.3")):
            connection = self.connect(phone, tls12=tls12)
            self.assertTrue(connection.ask("ping")["ok"])
            self.assertEqual(connection.stream.version(), version)
            self.assertFalse(connection.stream.session.has_ticket)
        for weak in ("PSK-AES128-GCM-SHA256", "PSK-CHACHA20-POLY1305", "DHE-PSK-AES128-GCM-SHA256",
                     "ECDHE-PSK-AES128-CBC-SHA256"):
            self.assertTrue(self.refused(phone, tls12=True, ciphers=weak), weak)
        self.assertEqual(hello_without_key_exchange(self.port, phone["identity"], phone["key"]), b"\x15")       # an alert

    def test_the_hello_above_is_well_formed(self):
        """A server that allows it does answer: so the alert there is about the missing key exchange and nothing else."""
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.set_ciphers(phone_server.CIPHERS)
        tls.set_psk_server_callback(lambda name: b"k" * 32)
        tls.options |= 0x400
        with socket.create_server((HERE, 0)) as listening:
            def serve():
                with contextlib.suppress(OSError), listening.accept()[0] as one:
                    tls.wrap_socket(one, server_side=True)
            threading.Thread(target=serve, daemon=True).start()
            self.assertEqual(hello_without_key_exchange(listening.getsockname()[1], "x", b"k" * 32), b"\x16")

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


@NEEDS_PSK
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
        time.sleep(phone_server.HANDSHAKE_SECONDS + 1)
        self.assertEqual(len([one for one in host.door.callers if not one.visiting]), 0)
        self.assertEqual(host.door._failures, {})       # and nobody was refused for being pushed out or silent
        [one.close() for one in held]

    @unittest.skipUnless(sys.platform.startswith("linux"), "only there 127.x.y.z are many addresses")
    def test_a_crowd_from_many_addresses_does_not_either(self):
        host, phone = self.paired()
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

    def test_who_makes_room(self):
        door = phone_server.Door()

        def comes(address, since, named=None, known=False):
            caller = phone_server.Caller(mock.Mock(), address)
            caller.since, caller.named, caller.known = since, named, known
            return caller, door.let_in(caller)[1]
        phone, _ = comes("10.0.0.1", 1, "phone", True)
        stranger, _ = comes("10.0.0.2", 2, "stranger")
        silent, _ = comes("10.0.0.3", 3)
        busy = [comes("10.0.0.4", 4 + number)[0] for number in range(2)]
        for number in range(phone_server.MOST_ARRIVING - 5):
            comes("10.0.1.%d" % number, 10 + number)
        self.assertIs(comes("10.9.9.9", 99)[1], busy[0])            # said nothing, from the busiest address, the oldest
        door.callers = [phone, stranger] * 16
        self.assertIs(comes("10.9.9.9", 99)[1], stranger)
        door.callers = [phone] * 32
        self.assertIs(comes("10.9.9.9", 99)[1], phone)

    def test_four_finished_connections_from_one_address(self):
        host, phone = self.paired()
        for _ in range(phone_server.MOST_VISITING_EACH):
            self.assertTrue(self.connect(phone).ask("ping")["ok"])
        self.assertTrue(self.refused(phone))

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
        self.until(lambda: (HERE, tablet["identity"]) in host.door._refused_until)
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
        host._finder = phone_server.Finder()
        code = self.code()                              # a code's secret finds nothing
        self.until(lambda: code["identity"] in host._keys)
        self.assertIsNone(looks_for(self.port, code["key"], seconds=0.5))


@NEEDS_PSK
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


@NEEDS_PSK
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
        self.assertEqual(set(said), {"v", "id", "ok", "device", "identity", "key", "machine", "port"})
        self.assertRegex(said["identity"], "^slp1:d:[0-9a-f]{32}$")
        self.assertEqual((said["machine"]["id"], said["port"]), (code["machine"], self.port))
        connection = self.connect({"identity": said["identity"], "key": raw(said["key"])})
        hello = connection.ask("hello")
        self.assertEqual((hello["protocol"], hello["device"]), (1, said["device"]))
        self.assertEqual(hello["ops"], ["hello", "ping", "report", "watch", "mode", "reorder"])
        answer = connection.ask("report")
        self.assertRegex(answer["etag"], "^[0-9a-f]{16}$")
        now = answer["report"]
        self.assertEqual((now["schema"], now["machine"]["id"], now["phone"]), (1, code["machine"], {"on": True, "phones": 1}))
        one, two = (job["name"] for job in now["waiting"])
        self.assertEqual(connection.ask("reorder", move=two, before=one), {"v": 1, "id": 3, "ok": True})
        self.assertEqual([job["name"] for job in connection.ask("report")["report"]["waiting"]], [two, one])
        self.assertEqual(connection.ask("reorder", move="gone", before=one)["error"], "not_waiting")
        for wrong in ({"move": one}, {"move": one, "before": one}, {"move": [1], "before": one}):
            self.assertEqual(connection.ask("reorder", **wrong)["error"], "bad_request")
        mode = connection.ask("mode", mode="using")["mode"]
        self.assertEqual((set(mode), mode["mode"]), ({"mode", "set", "until", "by"}, "using"))
        self.assertEqual(person.switch()["mode"], "using")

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
        seen = dict(report.document(), running=[{"job": "x", "minutes": 1.0, "memory_now_gb": 1.0}])
        with mock.patch.object(phone_session, "REPORT_SECONDS", 0), \
                mock.patch.object(report, "document", lambda: json.loads(json.dumps(seen))):
            made = phone_session.Report()
            etag = made.now()[0]
            seen["running"][0]["memory_now_gb"], seen["live"], seen["time"] = 2.0, {}, "later"
            self.assertEqual((made.now()[0], made.now()[1]["running"][0]["memory_now_gb"]), (etag, 2.0))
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


@NEEDS_PSK
class Shown(Phones):
    """Pairing from the page and from a terminal, the way the person does it."""

    def setUp(self):
        super().setUp()
        self.answer, self.boxes = True, []
        self.replace(person, "says_yes", lambda question: self.boxes.append(question) or self.answer)
        self.replace(phone_state, "PORT", self.port)
        self.replace(phone_state, "_OFF", dict(phone_state._OFF, port=self.port))

    def serve_page(self):
        thread = threading.Thread(target=page.serve, daemon=True)
        thread.start()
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

        def end():                                      # or its phone host would answer for the next test
            self.replace(page, "CLOSES_AFTER_SECONDS", 0)
            with contextlib.suppress(OSError):
                ask()
            thread.join(15)
        self.addCleanup(end)
        return ask, thread

    def test_the_page_pairs_shows_and_forgets_a_phone(self):
        ask, _ = self.serve_page()
        self.assertEqual((ask()[1]["phone_link"]["on"], self.is_open()), (False, False))
        for body in ({"what": "pair"}, {"what": "pair", "number": "7"}, {"what": "pair", "number": True}, {"what": "x"}, {}):
            self.assertGreaterEqual(ask(dict(body, do="phone"))[0], 400)
        self.assertEqual(self.boxes, [])
        self.answer = False
        self.assertEqual(ask({"do": "phone", "what": "pair", "number": 4821})[0], 403)
        self.assertFalse(phone_state.load()["on"])
        self.assertIn("4821", self.boxes[0])
        self.answer = True
        with mock.patch.object(page, "QUIET_AFTER_NO_SECONDS", 0):
            code, said = 409, None
            with mock.patch.object(page.time, "monotonic", lambda then=time.monotonic: then() + 61):
                code, said = ask({"do": "phone", "what": "pair", "number": 4821})
        self.assertEqual(code, 200, said)
        opened, code = phone_state.load()["pairing"], self.open_code()
        now = ask()[1]["phone_link"]
        self.assertEqual((now["on"], now["open_code"], said["code"]), (True, opened["id"], opened["id"]))
        self.assertNotIn(phone_state.as_text(code["key"]), json.dumps(ask()[1]))      # only the page that asked has it, as squares
        self.until(self.is_open)
        phone_id = self.connect(code).ask("pair", name="Pixel 8")["device"]["id"]
        now = ask()[1]["phone_link"]
        self.assertEqual((now["open_code"], [one["name"] for one in now["phones"]]), (None, ["Pixel 8"]))
        self.assertEqual(ask({"do": "phone", "what": "forget", "phone": phone_id})[0], 200)
        self.assertEqual((phone_state.load()["on"], phone_state.load()["devices"]), (False, []))
        self.until(lambda: not self.is_open())

    def test_the_page_stays_while_a_phone_is_connected_and_then_closes_the_port(self):
        phone_state.open_code(self.port)
        phone = self.add_phone()
        who = {"identity": "slp1:d:" + phone["id"], "key": phone["key"]}
        ask, thread = self.serve_page()
        self.until(self.is_open)
        connection = self.connect(who)
        self.assertTrue(connection.ask("ping")["ok"])
        self.replace(page, "CLOSES_AFTER_SECONDS", 0)
        thread.join(7)
        self.assertTrue(thread.is_alive() and connection.ask("ping")["ok"])
        connection.close()
        thread.join(15)
        self.assertFalse(thread.is_alive() or self.is_open())

    def test_the_terminal_pairs_and_answers_until_it_is_ended(self):
        said, printed, ended = [], [], threading.Event()
        self.replace(phone, "_wait_until", lambda done: self.until(lambda: ended.is_set() or done(), 60))
        options = mock.Mock(what="pair", port=self.port, host=["192.168.1.9"], json=False)
        with mock.patch.object(phone.signal, "signal"), \
                mock.patch.object(phone_qr, "text", lambda squares: "%d squares" % len(squares)), \
                mock.patch.object(phone, "print", lambda *words, **more: printed.append(words[0]), create=True):
            thread = threading.Thread(target=lambda: said.append(phone.command(options, said.append, lambda *given: True)))
            thread.start()
            self.until(self.is_open)
            self.connect(self.open_code()).ask("pair", name="Pixel")
            self.until(lambda: any("Paired: Pixel, just now" in str(one) for one in said))
            ended.set()
            thread.join(15)
        self.assertEqual(said[-1], None)
        self.assertIn("squares", printed[0])
        self.assertFalse(self.is_open())
        self.assertEqual((phone_state.load()["on"], phone_state.load()["pairing"]), (True, None))

    def test_serve_runs_as_a_program_of_its_own(self):
        phone_state.open_code(self.port)
        phone = self.add_phone()
        child = self.popen("phone", "serve", program=os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone_here.py"))
        self.until(self.is_open)
        who = {"identity": "slp1:d:" + phone["id"], "key": phone["key"]}
        self.assertTrue(self.connect(who).ask("ping")["ok"])
        phone_state.turn(False)
        self.until(lambda: not self.is_open())
        self.assertIsNone(child.poll())
        self.assertEqual(self.sl("phone", "serve")[0], 1)           # off: nobody to answer


if __name__ == "__main__":
    unittest.main()
