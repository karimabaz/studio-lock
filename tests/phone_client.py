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


def text(raw_bytes):
    """Bytes as base64url without padding."""
    return base64.urlsafe_b64encode(raw_bytes).rstrip(b"=").decode()


def scan(link):
    """What the QR code's link says; ValueError when it isn't as the protocol has it."""
    if not re.match(r"b7sl://pair\?v=2&id=[0-9a-f]{32}&n=[A-Za-z0-9._~%-]{0,64}&h=[0-9a-f.:,]*&p=\d{4,5}&s=[\w-]{43}"
                    r"&i=[0-9a-f]{16}&c=[\w-]{43}$", link, re.ASCII):
        raise ValueError("not a pairing link: " + link)
    said = dict(part.split("=", 1) for part in link.split("?", 1)[1].split("&"))
    return {"machine": said["id"], "name": urllib.parse.unquote(said["n"]), "port": int(said["p"]), "key": raw(said["s"]),
            "addresses": [one for one in said["h"].split(",") if one], "who": "p:" + said["i"], "c": said["c"]}


class WrongComputer(OSError):
    """Another certificate than the QR code's: nothing was sent."""


class Connection:
    """TLS with the computer whose certificate has this fingerprint, then one JSON object a line. Raises OSError when it doesn't
    get in."""

    def __init__(self, port, fingerprint, tls12=False, ciphers="DEFAULT", address="127.0.0.1", before=None):
        self.kept, self.number = b"", 0
        self.tls = tls = before.tls if before else ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE         # the fingerprint alone decides
        if tls12:
            tls.maximum_version = ssl.TLSVersion.TLSv1_2
        tls.set_ciphers(ciphers)
        plain = socket.create_connection((address, port), timeout=10)
        try:
            self.stream = tls.wrap_socket(plain, session=before and before.stream.session)      # tries to resume that one
        except BaseException:
            plain.close()
            raise
        if text(hashlib.sha256(self.stream.getpeercert(True)).digest()) != fingerprint:
            self.close()
            raise WrongComputer()

    def prove(self, who, key):
        """Say who this is. Returns the answer, None when the computer closed the connection."""
        return self.ask("auth", who=who, key=text(key))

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
        except (socket.timeout, ConnectionResetError):
            return None
    if said[:4] != b"SLR1" or said[6:] != hmac.new(finder, b"answer" + nonce + said[4:6], "sha256").digest():
        raise AssertionError("an answer nobody can trust: %r" % said)
    return struct.unpack(">H", said[4:6])[0]
