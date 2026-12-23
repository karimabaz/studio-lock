"""The parts of Phone link that need no TLS, so they run on every Python: the QR code, whose addresses are answered, and the
keys, checked against the examples in PHONE-LINK.md."""
import hashlib
import hmac
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import traceback
import unittest
from unittest import mock

from helpers import ROOT, OwnFolder
from phone_client import LABEL, scan

from studiolock import board, phone, phone_certificate, phone_network, phone_qr, phone_state, report, store, turns

HOME = "192.168.1.20"
TAILSCALE, TAILSCALE_6 = "100.101.102.103", "fd7a:115c:a1e0::5"
with open(os.path.join(ROOT, "PHONE-LINK.md"), encoding="utf-8") as file:
    PROTOCOL = file.read()
EXAMPLE = re.search(r"^b7sl://pair\?v=1&id=8f\S+$", PROTOCOL, re.M).group()


def digest(squares):
    """A QR code as 16 letters. The ones below came from another maker (python-qrcode) and a scanner (zbar) read them back."""
    return hashlib.sha256("\n".join("".join("01"[dark] for dark in row) for row in squares).encode()).hexdigest()[:16]


class Certificate(unittest.TestCase):
    """Made by this very system, as on the person's computer."""

    def test_it_is_made_and_serves_tls(self):
        begun = time.monotonic()
        pem = phone_certificate.make()
        print("made in %.1f s" % (time.monotonic() - begun), end=" ", flush=True)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        store.write_text(os.path.join(folder, "x.pem"), pem)
        server, client = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER), ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        server.load_cert_chain(os.path.join(folder, "x.pem"))
        client.check_hostname = False
        client.load_verify_locations(os.path.join(folder, "x.pem"))         # so its dates and signature are looked at
        for version in (ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3):
            client.minimum_version, client.maximum_version = ssl.TLSVersion.TLSv1_2, version
            one, other = socket.socketpair()
            with one, other:
                there = threading.Thread(target=lambda: server.wrap_socket(one, server_side=True).close())
                there.start()
                with client.wrap_socket(other) as stream:
                    seen, about = stream.getpeercert(True), stream.getpeercert()
                    self.assertEqual(stream.cipher()[0], "ECDHE-ECDSA-AES256-GCM-SHA384" if version == ssl.TLSVersion.TLSv1_2
                                     else "TLS_AES_256_GCM_SHA384")
                there.join()
        self.assertEqual(hashlib.sha256(seen).digest(), phone_certificate.fingerprint(pem))
        self.assertEqual(about["subject"], ((("commonName", "Studio Lock"),),))
        self.assertEqual(about["issuer"], about["subject"])
        self.assertGreater(ssl.cert_time_to_seconds(about["notAfter"]), time.time() + 50 * 365 * 86400)
        self.assertNotEqual(phone_certificate.make(), pem)

    @unittest.skipUnless(os.name == "nt", "Windows' own stores")
    def test_windows_keeps_nothing_of_it(self):
        look = ("(Get-ChildItem Cert:\\CurrentUser, Cert:\\LocalMachine -Recurse | Where-Object Subject -like '*Studio Lock*' | "
                "Measure-Object).Count; (Get-ChildItem \"$env:APPDATA\\Microsoft\\Crypto\" -Recurse -Force -File | "
                "Measure-Object).Count")
        environment = {name: value for name, value in os.environ.items() if name.upper() != "PSMODULEPATH"}

        def kept():
            return subprocess.run([phone_certificate.maker(), "-NoProfile", "-Command", look], env=environment, check=True,
                                  stdout=subprocess.PIPE).stdout.split()
        before = kept()
        phone_certificate.make()
        self.assertEqual(kept(), before)
        self.assertEqual(before[0], b"0")

    def test_trouble_is_one_sentence_without_the_key(self):
        def fails(*given):
            raise subprocess.CalledProcessError(1, "openssl", b"SECRET")
        for trouble in (mock.patch.object(phone_certificate, "maker", lambda: None),
                        mock.patch.object(phone_certificate.machine, "output", fails)):
            with trouble, self.assertRaises(ValueError) as raised:
                phone_certificate.make()
            self.assertNotIn("SECRET", "".join(traceback.format_exception(None, raised.exception, None)))


class QrCode(unittest.TestCase):
    def test_known_codes(self):
        arabic = "\u0627\u0633\u062a\u0648\u062f\u064a\u0648".encode() * 15
        for data, mask, known in (
                (b"hello", 3, "75b99c66edebbd90"), (b"hello", None, "52a7aa67e7296ede"),
                (EXAMPLE.encode(), 6, "f87ea135a3e92c2a"), (EXAMPLE.encode(), None, "db440f2f4d5ad2ac"),
                (bytes(range(256)), 2, "52299d49b84e5307"), (bytes(range(256)), None, "6a045f467423b47c"),
                (arabic, 7, "1046c09616e048e4"), (arabic, None, "15d2e193adfd6d9b")):
            self.assertEqual(digest(phone_qr.code(data, mask)), known, (data[:20], mask))

    def test_the_smallest_version_that_holds_it(self):
        for version, most in ((1, 14), (2, 26), (5, 84), (9, 180), (10, 213), (15, 412), (20, 666)):
            self.assertEqual(len(phone_qr.code(b"a" * most, 0)), 17 + 4 * version)
        with self.assertRaises(ValueError):
            phone_qr.code(b"a" * 667)

    def test_in_a_terminal(self):
        squares = phone_qr.code(b"hello")
        for colors in (True, False):
            lines = phone_qr.text(squares, colors, "utf-8").replace("\x1b[30;47m", "").replace("\x1b[0m", "").split("\n")
            seen = [[half == colors for half in halves] for line in lines
                    for halves in zip(*[(letter in "\u2580\u2588", letter in "\u2584\u2588") for letter in line])]
            self.assertEqual([row[4:-4] for row in seen[4:4 + len(squares)]], squares)
            self.assertFalse(any(seen[0]) or any(row[0] or row[-1] for row in seen))       # a light border all around
        plain = phone_qr.text(squares, False, "cp1252").split("\n")
        self.assertEqual([[line[at] == "#" for at in range(8, len(line) - 8, 2)] for line in plain[4:-5]], squares)


class Networks(OwnFolder):
    def answered(self, *mine, added=None):
        """The networks that are answered on a computer with these addresses."""
        with mock.patch.object(phone_network, "_this_computers", lambda: list(mine)), \
                mock.patch.object(socket, "if_nameindex", lambda: [(1, "eth0")], create=True), \
                mock.patch.object(store, "config", lambda part: {"phone": {"networks": added}}[part]):
            return phone_network.own_networks()

    def test_only_the_persons_own_addresses(self):
        networks = self.answered(HOME)
        for address in ("192.168.1.5", "10.1.2.3", "172.20.0.1", "127.0.0.1", "::1", "fd00::1", TAILSCALE_6, "fe80::1%eth0",
                        "::ffff:192.168.1.5", "169.254.1.1"):
            self.assertTrue(phone_network.is_own(address, networks), address)
        for address in ("8.8.8.8", "203.0.113.5", "172.32.0.1", "2001:4860::8888", "::ffff:8.8.8.8", TAILSCALE, "", "x", None,
                        "0.0.0.0", "::", "64:ff9b::7f00:1"):
            self.assertFalse(phone_network.is_own(address, networks), address)

    def test_the_range_providers_share_counts_only_with_tailscale(self):
        self.assertFalse(phone_network.is_own(TAILSCALE, self.answered(HOME, TAILSCALE)))
        self.assertTrue(phone_network.is_own(TAILSCALE, self.answered(HOME, TAILSCALE, TAILSCALE_6)))
        with mock.patch.object(socket, "if_nameindex", lambda: [(1, "Tailscale0")], create=True), \
                mock.patch.object(phone_network, "_this_computers", lambda: []):
            self.assertTrue(phone_network.is_own(TAILSCALE, phone_network.own_networks()))
        self.assertTrue(phone_network.is_own(TAILSCALE, self.answered(HOME, added=["100.64.0.0/10"])))

    def test_no_setting_opens_it_to_the_internet(self):
        public = ["0.0.0.0/0", "::/0", "8.8.8.0/24", "2001:4860::/32", "10.0.0.0/7", "x", None, 5, ["10.0.0.0/8"]]
        networks = self.answered(HOME, added=public + ["%d.0.0.0/8" % number for number in range(256)])
        for address in ("8.8.8.8", "1.1.1.1", "11.0.0.1", "2001:4860::8888", "0.0.0.5"):
            self.assertFalse(phone_network.is_own(address, networks), address)
        for wrong in ("10.0.0.0/8", 5, {}, None):
            self.assertEqual(len(self.answered(HOME, added=wrong)), len(self.answered(HOME)))
        many = self.answered(HOME, added=["100.64.%d.0/24" % number for number in range(40)])
        self.assertEqual(len(many), len(self.answered(HOME)) + phone_network.MOST_ADDED)

    def test_the_addresses_in_the_code(self):
        many = ["fe80::1", TAILSCALE_6, "127.0.0.1", TAILSCALE, "8.8.8.8", HOME, HOME, "::1"]
        many += ["10.0.0.%d" % number for number in range(9)]
        with mock.patch.object(phone_network, "_this_computers", lambda: many):
            self.assertEqual(phone_network.addresses(), [HOME] + ["10.0.0.%d" % number for number in range(7)])
        with mock.patch.object(phone_network, "_this_computers", lambda: [TAILSCALE_6, TAILSCALE, HOME]):
            self.assertEqual(phone_network.addresses(), [HOME, TAILSCALE, TAILSCALE_6])

    def test_finding_them_asks_nobody(self):
        with mock.patch.object(socket, "getaddrinfo", side_effect=AssertionError("a lookup")), \
                mock.patch.object(socket.socket, "sendto", side_effect=AssertionError("sent"), create=True):
            for address in phone_network.addresses():
                self.assertTrue(phone_network.is_own(address, phone_network.own_networks()))

    def test_an_ipv6_home_counts_as_one_address(self):
        self.assertEqual(phone_network.household("fd00:1:2:3:aaaa::1"), phone_network.household("fd00:1:2:3:bbbb::9"))
        self.assertNotEqual(phone_network.household("fd00:1:2:3::1"), phone_network.household("fd00:1:2:4::1"))
        self.assertEqual(phone_network.household("::ffff:192.168.1.5"), "192.168.1.5")


class Keys(OwnFolder):
    def setUp(self):
        super().setUp()
        self.addCleanup(shutil.rmtree, phone_state.folder(), True)

    def test_the_example_link(self):
        said = scan(EXAMPLE)
        self.assertEqual((said["key"], said["name"]), (bytes(range(32)), "Studio PC"))
        code = phone_state.open_code(said["port"])
        with mock.patch.object(phone_state, "keys", lambda state: {"slp1:p:" + code: bytes(range(32))}):
            made = phone.code_link(code, {"id": said["machine"], "name": said["name"]}, said["addresses"])
        self.assertEqual(made.replace(code, said["identity"][7:]), EXAMPLE)

    def test_the_protocol_page_names_every_field_of_the_report(self):
        with board.locked():
            now = board.load()
            now["holds"] = [dict(board.identity(os.getpid()), id="h", owner="x", type="other", job="x", resources=["thing"],
                                 started=store.now_text(), paused={"time": 0, "pids": []})]
            now["queue"] = [dict(now["holds"][0], id="q", engine=turns.ENGINE, at=0.0, mem_gb=1.0)]
            board.save(now)
        described = PROTOCOL.split("## The report")[1].split("What the full Studio Lock 4 sends")[0]
        for name, value in report.document().items():
            parts = value if isinstance(value, list) else [value]
            for part in [name] + [name for one in parts if isinstance(one, dict) for name in one]:
                self.assertRegex(described, r"`%s`|\W%s\[\]" % (part, part) if not part.startswith(("keep_", "budget_")) else "keep_")

    def test_the_example_keys(self):
        key = phone_state.derived(b"0" * 64, "device key", "00112233445566778899aabbccddeeff")
        finder = phone_state.derived(key, "discovery key")
        for made in (key.hex(), phone_state.as_text(key), finder.hex()):
            self.assertIn(made, PROTOCOL)
        nonce, port = bytes(range(16)), (47823).to_bytes(2, "big")
        self.assertIn((b"SLD1" + nonce + hmac.new(finder, b"probe" + nonce, "sha256").digest()).hex(), PROTOCOL)
        self.assertIn((b"SLR1" + port + hmac.new(finder, b"answer" + nonce + port, "sha256").digest()).hex(), PROTOCOL)

    def test_a_codes_secret_is_as_the_protocol_says(self):
        code = phone_state.open_code()
        state = phone_state.load()
        with open(phone_state.file_path("person.key"), "rb") as file:
            person_key = file.read()
        told = scan(phone.code_link(code, report.identity(), []))
        self.assertEqual(told["key"], hmac.new(person_key, LABEL + b"pairing secret\0%s\0%d" % (
            code.encode(), state["pairing"]["expires"]), "sha256").digest())
        self.assertEqual((told["port"], told["addresses"], told["machine"]), (47823, [], report.identity()["id"]))

    def test_any_name_and_id_keep_the_link_whole(self):
        code = phone_state.open_code()
        for name in ("\u0627\u0633\u062a\u0648\u062f\u064a\u0648 " * 10, "a&h=6.6.6.6&s=x#?", "\U0001f600" * 20, "x" * 200):
            told = scan(phone.code_link(code, {"id": "f" * 32, "name": name}, [HOME]))
            self.assertTrue(told["name"] and name.startswith(told["name"]))
            self.assertEqual(told["addresses"], [HOME])
        self.assertIn("id=f%26h%3D6.6.6.6&n=", phone.code_link(code, {"id": "f&h=6.6.6.6", "name": "x"}, []))

    def test_a_code_that_another_replaced_says_so(self):
        first = phone_state.open_code()
        phone_state.open_code()
        with self.assertRaisesRegex(ValueError, "another code took the place"):
            phone.code_link(first, report.identity(), [])

    def test_a_code_that_ran_out_can_not_be_used(self):
        with mock.patch.object(phone_state, "CODE_SECONDS", 0):
            self.assertEqual(phone_state.use_code(phone_state.open_code()), "over")

    @unittest.skipIf(os.name == "nt", "there the folder is in the person's own profile")
    def test_a_folder_of_another_user_is_never_used(self):
        phone_state.open_code()
        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
            self.assertTrue(phone_state.load(1)["refused"])

    def test_a_file_nested_without_end_counts_as_refused(self):
        phone_state.open_code()
        with mock.patch.object(phone_state, "_signature", side_effect=RecursionError):      # from Python 3.14 on it can be read
            self.assertEqual((phone_state.load(1)["on"], phone_state.load(1)["refused"]), (False, True))
        store.write_text(phone_state.file_path(), '{"data":' + '{"on":' * 40000 + "1" + "}" * 40000 + ',"sig":"x"}')
        self.assertTrue(phone_state.load(1)["refused"])

    def test_the_folder_is_beside_the_board_or_in_the_persons_profile(self):
        self.assertEqual(phone_state.folder(), self.home + "-private")
        phone_state.open_code()
        if os.name == "nt":
            os.environ["STUDIO_LOCK_BOARD"] = "C:\\B7Dev\\studio_board.json"
            self.assertTrue(phone_state.folder().lower().startswith(os.environ["LOCALAPPDATA"].lower()))
            self.assertRegex(phone_state.folder(), r"\\Studio Lock\\private\\B7Dev-[0-9a-f]{8}$")
        else:
            for name in ("", "phones.json", "person.key"):
                self.assertEqual(os.stat(phone_state.file_path(name)).st_mode & 0o077, 0, name)

    def test_a_key_that_can_not_be_read_loses_no_phone(self):
        code = phone_state.open_code()
        phone_state.use_code(code)
        phone_state.add_phone(code, "Pixel 8")
        with mock.patch.object(phone_state, "_person_key", lambda: None):
            self.assertTrue(phone_state.load()["refused"])
            with self.assertRaises(Exception):
                phone_state.turn(False)
        self.assertEqual(len(phone_state.load()["devices"]), 1)

    def test_the_full_version_knows_the_same_phones(self):
        """So a phone stays paired when the version is changed, or changed back."""
        full = subprocess.run(["git", "-C", ROOT, "show", "origin/claude/full-v4-on-the-pc:studio_lock.py"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if full.returncode:
            self.skipTest("the full version isn't in this copy of the repository")
        with open(self.path("full.py"), "wb") as file:
            file.write(full.stdout)
        code = phone_state.open_code()
        phone_state.use_code(code)
        paired = phone_state.add_phone(code, "Pixel 8")
        out = self.sl("phone", "list", program=self.path("full.py"))[1]
        self.assertIn("Phone link is on", out)
        self.assertIn(paired["id"][:8], out)
        self.sl("phone", "off", program=self.path("full.py"))
        now = phone_state.load()
        self.assertEqual((now["on"], [one["id"] for one in now["devices"]], now["refused"]), (False, [paired["id"]], False))


if __name__ == "__main__":
    unittest.main()
