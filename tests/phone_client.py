"""A phone, written from PHONE-LINK.md alone: it takes nothing from Studio Lock's own code, so it notices when the program and
its protocol part ways."""
import base64
import hashlib
import hmac
import json
import os
import re
import socket
import ssl
import struct
import urllib.parse

LABEL = b"studio-lock phone link v1\x00"


def raw(text):
    """The bytes of a base64url text without padding."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def scan(link):
    """What the QR code's link says; ValueError when it isn't as the protocol has it."""
    if not re.match(r"b7sl://pair\?v=1&id=[0-9a-f]{32}&n=[A-Za-z0-9._~%-]{0,64}&h=[0-9a-f.:,]*&p=\d{4,5}&s=[\w-]{43}"
                    r"&i=slp1:p:[0-9a-f]{16}$", link, re.ASCII):
        raise ValueError("not a pairing link: " + link)
    said = dict(part.split("=", 1) for part in link.split("?", 1)[1].split("&"))
    return {"machine": said["id"], "name": urllib.parse.unquote(said["n"]), "port": int(said["p"]), "key": raw(said["s"]),
            "addresses": [one for one in said["h"].split(",") if one], "identity": said["i"]}


class Connection:
    """TLS with a pre-shared key, then one JSON object a line. Raises OSError when it doesn't get in."""

    def __init__(self, port, identity, key, tls12=False, ciphers="ECDHE-PSK-CHACHA20-POLY1305", address="127.0.0.1"):
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
        if tls12:
            tls.maximum_version = ssl.TLSVersion.TLSv1_2
        tls.set_ciphers(ciphers)
        tls.set_psk_client_callback(lambda hint: (identity, key))
        plain = socket.create_connection((address, port), timeout=10)
        try:
            self.stream = tls.wrap_socket(plain)
        except BaseException:
            plain.close()
            raise
        self.kept, self.number = b"", 0

    def send(self, line):
        self.stream.sendall(line if isinstance(line, bytes) else (json.dumps(line) + "\n").encode())

    def hear(self, seconds=15):
        """The next line, or None when the computer closed the connection."""
        self.stream.settimeout(seconds)
        while b"\n" not in self.kept:
            try:
                more = self.stream.recv(65536)
            except (ConnectionResetError, ConnectionAbortedError):
                return None
            if not more:
                return None
            self.kept += more
        line, self.kept = self.kept.split(b"\n", 1)
        return json.loads(line)

    def ask(self, op, **more):
        self.number += 1
        self.send(dict({"op": op, "id": self.number}, **more))
        said = self.hear(45)
        if said and said.get("id") != self.number:
            raise AssertionError("an answer to something else: %r" % said)
        return said

    def close(self):
        self.stream.close()


def looks_for(port, key, probe=None, nonce=None, seconds=1.5):
    """Send a discovery probe. Returns the port the computer answers with, None when it stays silent, or raises when the answer
    isn't proven."""
    finder = hmac.new(key, LABEL + b"discovery key", "sha256").digest()
    nonce = nonce or os.urandom(16)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as way:
        way.settimeout(seconds)
        way.sendto(probe or b"SLD1" + nonce + hmac.new(finder, b"probe" + nonce, "sha256").digest(), ("127.0.0.1", port))
        try:
            said = way.recvfrom(256)[0]
        except (TimeoutError, ConnectionResetError):
            return None
    if said[:4] != b"SLR1" or said[6:] != hmac.new(finder, b"answer" + nonce + said[4:6], "sha256").digest():
        raise AssertionError("an answer nobody can trust: %r" % said)
    return struct.unpack(">H", said[4:6])[0]


def hello_without_key_exchange(port, identity, key):
    """The first byte of the answer to a TLS 1.3 hello that offers its key with psk_ke only, so without a fresh key exchange.
    No TLS library lets a client ask for that, so it is written out here."""
    def label(secret, name, context=b""):
        full = b"tls13 " + name
        info = struct.pack(">HB", 32, len(full)) + full + bytes([len(context)]) + context
        return hmac.new(secret, info + b"\x01", "sha256").digest()

    def extension(number, body):
        return struct.pack(">HH", number, len(body)) + body
    name = identity.encode()
    names = struct.pack(">HH", len(name) + 6, len(name)) + name + bytes(4)
    versions = extension(43, b"\x02\x03\x04") + extension(45, b"\x01\x00")
    body = (b"\x03\x03" + os.urandom(32) + b"\x20" + os.urandom(32) + b"\x00\x02\x13\x01\x01\x00" +
            struct.pack(">H", len(versions) + 4 + len(names) + 35) + versions + struct.pack(">HH", 41, len(names) + 35) + names)
    begun = b"\x01" + (len(body) + 35).to_bytes(3, "big") + body
    early = hmac.new(bytes(32), key, "sha256").digest()
    finished = label(label(early, b"ext binder", hashlib.sha256().digest()), b"finished")
    hello = begun + b"\x00\x21\x20" + hmac.new(finished, hashlib.sha256(begun).digest(), "sha256").digest()
    with socket.create_connection(("127.0.0.1", port), timeout=10) as way:
        way.sendall(b"\x16\x03\x01" + struct.pack(">H", len(hello)) + hello)
        return way.recv(1)
