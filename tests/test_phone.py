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
import urllib.request
import weakref
from unittest import mock

import phone_here
from helpers import PYTHON, ROOT, SLEEP, OwnFolder, python
from phone_client import Connection, hello_without_key_exchange, looks_for, raw, scan

from studiolock import (__version__, board, page, person, phone, phone_network, phone_qr, phone_server, phone_session, phone_state, process,
                        report, serving, store, tickets, turns)

NEEDS_PSK = unittest.skipIf(phone_server.why_not(), "Phone link needs Python 3.13 with TLS-PSK")
HERE = "127.0.0.1"
OLDER = os.environ.get("TEST_OLDER_PYTHON") or shutil.which("python3.12")       # one that can't answer phones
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

    def end_server(self):
        """End the page's server that a job or `phone pair` started in the background."""
        said = store.read_json(self.path("page.json"))
        if said and said["pid"] != os.getpid():
            process.stop({said["pid"]: said["pid_start"]})

    def end_background(self):
        self.end_server()
        with contextlib.suppress(FileNotFoundError), open(self.path("background.txt")) as file:
            process.stop({int(pid): int(started) for pid, started in map(str.split, file) if started != "None"})

    def listen_here_only(self, version):
        """Have this copy of Studio Lock listen on 127.0.0.1 only: a test opens nothing to the network."""
        with open(os.path.join(version, "studiolock", "phone_server.py"), "a") as file:
            file.write('\nEVERYWHERE = ((socket.AF_INET, "127.0.0.1"),)\n')

    def layout(self, *names):
        """The real door with these versions beside it, each a copy of this one that listens on 127.0.0.1 only. Returns the door
        and the file that names the version used, which is the first."""
        shared = self.path("shared")
        for name in names:
            shutil.copytree(os.path.join(ROOT, "studiolock"), os.path.join(shared, "versions", name, "studiolock"),
                            ignore=shutil.ignore_patterns("__pycache__"))
            self.listen_here_only(os.path.join(shared, "versions", name))
        door, chosen = os.path.join(shared, "studio_lock.py"), os.path.join(shared, "versions", "current.txt")
        shutil.copyfile(os.path.join(ROOT, "studio_lock.py"), door)
        store.write_text(chosen, names[0] + "\n")
        return door, chosen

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
        program = os.path.join(there, "studiolock")     # the folder, as Studio Lock starts itself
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
        tls = host._tls(phone_server.Caller(mock.Mock(), HERE))
        self.assertTrue(tls.options & ssl.OP_NO_RENEGOTIATION)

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
        for most, left in (("PROBES_CHECKED", 2), ("PROBES_ANSWERED", 2)):      # from everyone together
            host._finder = phone_server.Finder()
            with mock.patch.object(phone_server, most, left):
                self.assertEqual([looks_for(self.port, phone["key"], seconds=0.5) for _ in range(3)], [self.port] * 2 + [None])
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

    def test_a_phone_that_does_not_read_is_not_waited_for(self):
        begun, (ours, theirs) = time.monotonic(), socket.socketpair()
        with ours, theirs, mock.patch.object(phone_session, "SEND_SECONDS", 0.3), self.assertRaises(TimeoutError):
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
            with contextlib.suppress(TimeoutError):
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


@NEEDS_PSK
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
        who = {"identity": "slp1:d:" + phone["id"], "key": phone["key"]}
        ask, thread = self.open_page()
        self.until(self.is_open)
        self.replace(page, "CLOSES_AFTER_SECONDS", 0)
        connection = self.connect(who)
        self.assertTrue(connection.ask("ping")["ok"])
        connection.close()                              # the phone falls asleep
        thread.join(7)
        self.assertTrue(thread.is_alive() and self.connect(who).ask("ping")["ok"])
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
        self.assertTrue(self.connect({"identity": known["identity"], "key": raw(known["key"])}).ask("ping")["ok"])

    def test_serve_runs_as_a_program_of_its_own(self):
        phone_state.open_code(self.port)
        phone = self.add_phone()
        child = self.popen("phone", "serve", program=PHONE_HERE)
        self.until(self.is_open)
        who = {"identity": "slp1:d:" + phone["id"], "key": phone["key"]}
        self.assertTrue(self.connect(who).ask("ping")["ok"])
        phone_state.turn(False)
        self.until(lambda: not self.is_open())
        self.assertIsNone(child.poll())
        self.assertEqual(self.sl("phone", "serve")[0], 1)           # off: nobody to answer



@NEEDS_PSK
class AlwaysThere(Phones):
    """A paired phone finds the computer whenever it is on, with nothing to start or keep open."""

    def job(self, *words, **env):
        """Run a job that does nothing; what it starts in the background stays on 127.0.0.1."""
        self.assertEqual(self.sl(*words or ("run",), "--", *python("pass"), program=PHONE_HERE, **env)[0], 0)

    def test_after_a_restart_the_first_job_brings_it_back(self):
        paired = self.add_phone()
        store.write_json(self.path("page.json"), {"pid": 1, "pid_start": -1, "key": "x", "phones": True, "root": ROOT})
        for words in (("run",), ("start",)):            # what an earlier start-up left names a process that is gone
            self.job(*words)
            self.until(self.is_open)
            self.assertTrue(self.connect({"identity": "slp1:d:" + paired["id"], "key": paired["key"]}).ask("ping")["ok"])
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
        self.replace(serving, "start", started.append)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_JOB": "x"}):
            serving.keep_for_phones()
        with mock.patch.object(store, "create", side_effect=PermissionError("a sandbox")):
            serving.keep_for_phones()
        with mock.patch.object(phone_server, "why_not", lambda: "no TLS-PSK"):
            serving.keep_for_phones()
        store.write_json(self.path(serving.TRIED), time.time() - serving.TRY_AGAIN_SECONDS + 60)
        serving.keep_for_phones()                       # an earlier start came to nothing
        self.assertEqual(started, [])
        store.write_json(self.path(serving.TRIED), time.time() - serving.TRY_AGAIN_SECONDS - 1)
        with mock.patch.object(store, "remove"):        # what a try left behind stands in nobody's way
            phone_state.may_write()
            self.assertTrue(phone_state.may_write())
        serving.keep_for_phones()
        self.assertEqual(started, [sys.executable])
        store.write_json(self.path("page.json"), dict(board.identity(os.getpid()), phones=True, root=serving.ROOT))
        serving.keep_for_phones()                       # there is one now
        self.assertEqual(started, [sys.executable])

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
        store.write_json(self.path("page.json"), dict(board.identity(os.getpid()), phones=True, root=serving.ROOT))
        with_one = took()
        print("\n  the look costs a job %.2f ms, with a phone paired %.2f ms" % (without, with_one))
        self.assertLess(max(without, with_one), 10)

    def test_a_server_that_can_not_answer_phones_makes_room_for_one_that_can(self):
        with mock.patch.object(phone_server, "why_not", lambda: "an older Python"):
            old = self.serve_page()
            self.until(serving.running)
        self.assertFalse(serving.running()["phones"])
        self.add_phone()
        self.job()
        self.until(self.is_open)
        self.assertTrue(serving.running()["phones"])
        old.join(10)
        self.assertFalse(old.is_alive())
        self.assertTrue(serving.running())                  # and it left the other one's file alone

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
        door, chosen = self.layout("4.1", "4.2")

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



@NEEDS_PSK
@unittest.skipUnless(OLDER, "needs an older Python too: TEST_OLDER_PYTHON")
class OwnPython(Phones):
    """Jobs and the page's icon use an older Python, and Studio Lock has one of its own beside the door."""

    def setUp(self):
        super().setUp()
        for words in ((), ("--door", "none"), ("--use", __version__)):
            subprocess.run([PYTHON, os.path.join(ROOT, "rollout", "put_in_place.py"), self.path("shared")] + list(words),
                           check=True, stdout=subprocess.DEVNULL)
        self.version = self.path("shared", "versions", __version__)
        self.listen_here_only(self.version)
        self.older = {"program": self.path("shared", "studio_lock.py"), "on": OLDER}
        self.own = self.path("shared", "python", *(["python.exe"] if os.name == "nt" else ["bin", "python3"]))

    def put_own(self):
        """The Python that TEST_OWN_PYTHON names, a folder on Windows, else the one that runs this test."""
        if os.environ.get("TEST_OWN_PYTHON"):
            shutil.copytree(os.environ["TEST_OWN_PYTHON"], self.path("shared", "python"))
        else:
            os.makedirs(os.path.dirname(self.own))
            os.symlink(sys.executable, self.own)

    def job(self):
        begun = time.monotonic()
        self.assertEqual(self.sl("run", "--", *python("pass"), **self.older)[0], 0)
        return time.monotonic() - begun

    def status(self, address):
        """What the page at this address shows."""
        where, key = address.strip().split("/#")
        ask = urllib.request.Request(where + "/status", headers={"X-Studio-Lock-Key": key})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(ask, timeout=20) as answer:
            return json.load(answer)

    def test_a_job_and_the_page_have_a_server_that_answers_phones(self):
        self.put_own()
        paired = self.add_phone()
        who = {"identity": "slp1:d:" + paired["id"], "key": paired["key"]}
        for _ in range(2):                              # the second time as after a restart
            self.job()
            self.until(self.is_open)
            self.assertTrue(self.connect(who).ask("report")["ok"])
            self.assertFalse(os.path.exists(self.path(serving.TRIED)))
            before = store.read_json(self.path("page.json"))
            now = self.status(self.sl("page", "--address", **self.older)[1])
            self.assertEqual((now["phone_link"]["why_not"], now["phone_link"]["on"]), (None, True))
            self.assertEqual(store.read_json(self.path("page.json")), before)               # the same server
            self.end_server()
            self.until(lambda: not self.is_open())
        self.assertIsNone(json.loads(self.sl("phone", "list", "--json", **self.older)[1])["why_not"])
        serve = self.popen("phone", "serve", **self.older)
        self.until(self.is_open)
        self.assertTrue(self.connect(who).ask("ping")["ok"])
        process.stop({serve.pid: process.start_time(serve.pid), **process.family(
            serve.pid, process.start_time(serve.pid), process.table())})

    def test_the_page_opened_from_the_older_one_offers_pairing(self):
        self.put_own()
        now = self.status(self.sl("page", "--address", **self.older)[1])
        self.assertEqual((now["phone_link"]["why_not"], store.read_json(self.path("page.json"))["phones"]), (None, True))

    def test_without_one_nothing_is_different(self):
        self.add_phone()
        self.job()
        time.sleep(1)
        self.assertFalse(os.path.exists(self.path("page.json")) or os.path.exists(self.path(serving.TRIED)))
        for what in ("pair", "on", "serve"):
            code, out = self.sl("phone", what, **self.older)
            self.assertEqual((code, "needs Python 3.13" in out), (1, True), out)
        now = self.status(self.sl("page", "--address", **self.older)[1])
        self.assertIn("needs Python 3.13", now["phone_link"]["why_not"])

    def test_a_broken_one_holds_nothing_up_and_is_not_tried_again_and_again(self):
        """An empty file, and a program that starts but is no Python."""
        self.add_phone()
        without = min(self.job() for _ in range(3))
        os.makedirs(os.path.dirname(self.own))
        for broken in (None, os.path.join(os.environ.get("SystemRoot", ""), "System32", "whoami.exe") if os.name == "nt" else
                       "/bin/false"):
            if broken:
                shutil.copy(broken, self.own)
            else:
                open(self.own, "w").close()
            os.chmod(self.own, 0o755)
            store.remove(self.path(serving.TRIED))
            self.assertLess(min(self.job() for _ in range(3)), without + 0.5)
            tried = self.until(lambda: store.read_json(self.path(serving.TRIED)))
            self.job()
            self.assertEqual(store.read_json(self.path(serving.TRIED)), tried)
            begun = time.monotonic()
            now = self.status(self.sl("page", "--address", **self.older)[1])                # it opens, without phones
            self.assertLess(time.monotonic() - begun, 15)
            self.assertIn("needs Python 3.13", now["phone_link"]["why_not"])
            code, out = self.sl("phone", "serve", **self.older)
            self.assertNotEqual(code, 0)
            self.assertTrue(broken or "can't be started" in out, out)
            self.end_server()

    def test_a_job_neither_loads_ssl_nor_starts_a_program_to_find_out(self):
        self.put_own()
        self.add_phone()
        code = """import sys
sys.path.insert(0, sys.argv[1])
from studiolock import cli, process
started = []
process.start_detached = lambda command, *more: started.append(command[0])
cli.main(["run", "--", sys.executable, "-c", "pass"])
print([started, "ssl" in sys.modules, "http.server" in sys.modules])"""
        done = subprocess.run([OLDER, "-c", code, self.version], stdout=subprocess.PIPE)
        self.assertEqual(done.stdout.decode().strip(), str([[self.own], False, False]))

    @unittest.skipUnless(os.name == "nt", "the box is Windows' own")
    def test_the_box_can_be_answered(self):
        """Studio Lock's own Python opens the real box, and a Yes in it counts. (Where there is no screen it says so.)"""
        self.put_own()
        code = """import ctypes, sys, threading, time
sys.path.insert(0, sys.argv[1])
from studiolock import person
def click():
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = ctypes.c_void_p
    for _ in range(200):
        box = user32.FindWindowW(None, "Studio Lock")
        if box:
            user32.PostMessageW(ctypes.c_void_p(box), 0x0111, ctypes.c_void_p(6), None)     # as a click on Yes
        time.sleep(0.05)
threading.Thread(target=click, daemon=True).start()
print(person.has_screen(), person.says_yes("A test asks. Never mind"))"""
        with open(self.path("box.py"), "w") as file:
            file.write(code)
        done = subprocess.run([self.own, "-I", "-S", self.path("box.py"), self.version], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
        print("\n  screen and answer:", done.stdout.decode().strip())
        self.assertIn(done.stdout.decode().strip(), ("True True", "False None"))


if __name__ == "__main__":
    unittest.main()
