"""The person's page: a small web server for this computer only, and its buttons.

It listens on 127.0.0.1 while the page is open and ends by itself half an hour after the last look, or stays while a phone is
paired, because it answers phones too (phone.py). Every request needs the
key the page was opened with. The key only lets one look and ask for less; whatever gives agents more room, moves a job or
breaks the glass needs a Yes in a box on the person's own screen, so a program that finds the key gains nothing.
"""
import hmac
import http.server
import json
import os
import secrets
import socketserver
import sys
import threading
import time
import webbrowser

from . import board, jobs, person, report, serving, store, turns

try:
    from . import phone, phone_server
except ImportError:                                     # a copy without Phone link
    phone = None

FILES = {"/": ("page.html", "text/html; charset=utf-8"), "/page.css": ("page.css", "text/css"),
         "/page.js": ("page.js", "text/javascript"), "/phone.js": ("phone.js", "text/javascript"),
         "/icon.ico": ("icon.ico", "image/x-icon")}
CLOSES_AFTER_SECONDS = 30 * 60
QUIET_AFTER_NO_SECONDS = 60


def address():
    """The page's address, with its key; the server is started when it isn't running."""
    said = _server(serving.python_for_phones()) or _server(None)        # without phones when that Python is broken
    if not said:
        raise ValueError("the page didn't start")
    return "http://127.0.0.1:%d/#%s" % (said["port"], said["key"])


def _server(for_phones):
    """What page.json says of the server, started if need be on the Python `for_phones`, which can answer phones, else on
    this one. None when it doesn't come."""
    wanted = {"for_phones": bool(for_phones), "on_screen": person.has_screen()}     # the page's questions have to be seen
    said = serving.running(**wanted)
    if said:
        return said
    try:
        child = serving.start(for_phones or sys.executable)
    except ValueError:
        return None
    until = time.monotonic() + 20
    while time.monotonic() < until:
        ended = child.poll() is not None                # (asked first: another one may have been quicker)
        said = serving.running(**wanted)
        if said or ended:
            return said
        time.sleep(0.1)
    return None


def show():
    """Open the page in the person's browser."""
    webbrowser.open(address())


class Server(http.server.ThreadingHTTPServer):
    """On Windows a port that may be used again can be taken by another program while this one listens on it."""
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        """As the class above does it, but without looking up this computer's own name: that takes some Macs half a minute."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


def serve():
    """The server's whole life. One that can answer phones, or show the person a question, takes the place of one that can't."""
    can = bool(phone) and not phone_server.why_not()
    with board.locked(lock=store.path("page.lock")):    # two starts at the same moment
        there = serving.running(for_phones=can, on_screen=person.has_screen())
        server = None if there else _new_server(can)
    if can:
        serving.is_there()
    if there:
        return
    phones = phone_server.Host().start() if can else None
    while _stays(server, phones):
        server.handle_request()
    server.server_close()
    if phones:
        phones.stop()
    with board.locked(lock=store.path("page.lock")):
        if (store.read_json(store.path("page.json")) or {}).get("key") == server.key:
            store.remove(store.path("page.json"))


def _stays(server, phones):
    """Someone looked lately, and neither another server nor another version has taken over. A paired phone may look at any
    moment, so as long as there is one the half hour doesn't begin."""
    said = store.read_json(store.path("page.json"))
    if serving.is_replaced(serving.ROOT) or isinstance(said, dict) and said.get("key") != server.key or \
            not os.path.lexists(store.path("page.json")):       # nobody finds it any more
        return False
    if phones and phones.is_wanted():
        server.used = time.monotonic()
        return True
    return time.monotonic() - server.used < CLOSES_AFTER_SECONDS


def _new_server(phones=False):
    server = Server(("127.0.0.1", 0), Handler)
    server.key, server.grants, server.used = secrets.token_urlsafe(24), set(), time.monotonic()
    server.question, server.emergency, server.quiet_until, server.timeout = threading.Lock(), threading.Lock(), 0.0, 5
    server.two_want_a_code = False
    store.write_json(store.path("page.json"), dict(board.identity(os.getpid()), port=server.server_port, key=server.key,
                                                   root=serving.ROOT, phones=phones, screen=person.has_screen()))
    return server


class Refused(Exception):
    """(HTTP status, what to tell the person)"""


class Handler(http.server.BaseHTTPRequestHandler):
    """One request."""
    timeout = 10

    def do_GET(self):
        self._answer(self._look)

    def do_POST(self):
        self._answer(self._act)

    def log_message(self, *about):
        """Nothing is written down about requests."""

    def _answer(self, act):
        try:
            here = "127.0.0.1:%d" % self.server.server_port
            if self.headers.get("Host") != here:        # a web page elsewhere that points its own name at this computer
                raise Refused(403, "wrong address")
            if self.command == "POST" and self.headers.get("Origin") != "http://" + here:
                raise Refused(403, "only Studio Lock's own page may do this")
            code, body, kind = act()
        except Refused as error:
            code, body, kind = error.args[0], json.dumps({"error": error.args[1]}).encode(), "application/json"
        except (board.BoardError, OSError, ValueError) as error:
            code, body, kind = 503, json.dumps({"error": "%s. Try again." % error}).encode(), "application/json"
        self.send_response(code)
        for name, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src "
                             "'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _check_key(self):
        if not hmac.compare_digest(self.headers.get("X-Studio-Lock-Key", "").encode(), self.server.key.encode()):
            raise Refused(403, "this page is from an earlier time. Open Studio Lock again")
        self.server.used = time.monotonic()

    def _look(self):
        if self.path in FILES:
            name, kind = FILES[self.path]
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", name), "rb") as file:
                return 200, file.read(), kind
        self._check_key()
        if self.path != "/status":
            raise Refused(404, "there is no such page")
        rows = report.finished(7)
        now = dict(report.document(rows), finished=rows[:-31:-1], phone_link=phone and phone.for_page(),
                   turned_by=person.turned_by())
        return 200, json.dumps(now).encode(), "application/json"

    def _act(self):
        self._check_key()
        size = self.headers.get("Content-Length", "")
        if self.path != "/act" or not size.isdigit() or int(size) > 2000:
            raise Refused(400, "that is no request of Studio Lock's page")
        asked = json.loads(self.rfile.read(int(size)))
        act = getattr(self, "_do_%s" % asked.get("do"), None) if isinstance(asked, dict) and asked.get("do") in (
            "switch", "break", "restore", "move", "resume", "phone") else None
        if not act:
            raise Refused(400, "that is no request of Studio Lock's page")
        return 200, json.dumps(act(asked)).encode(), "application/json"

    # ------------------------------------------------------------ the buttons

    def _person_agrees(self, question, *words):
        """True after a Yes; anything else is Refused. One question at a time, and a quiet minute after one that got no Yes:
        but neither ever holds back the emergency stop. When two ask for a phone's code at once neither gets one: the box
        that is open may be another program's, and a Yes to it would let that one in."""
        emergency = question == "break"
        asking = self.server.emergency if emergency else self.server.question
        if not asking.acquire(blocking=False):
            if question == "pair":
                self.server.two_want_a_code = True
                raise Refused(409, "Another program is asking. Click No in its box, then try again")
            raise Refused(409, "Studio Lock is asking already. Look for its box on your screen")
        try:
            if not emergency and time.monotonic() < self.server.quiet_until:
                raise Refused(409, "not now: the last question got no Yes. Try again in a minute")
            if question == "pair":
                self.server.two_want_a_code = False
            answer = person.says_yes(person.QUESTIONS[question] % words)
            if question == "pair" and self.server.two_want_a_code:
                raise Refused(409, "two programs asked for a code at once, so neither gets one. Try again")
            if not answer:
                self.server.quiet_until = max(self.server.quiet_until, 0 if emergency else
                                              time.monotonic() + QUIET_AFTER_NO_SECONDS)
                raise Refused(403, "nothing changed" if answer is False else "nothing changed: Studio Lock can't show its "
                              "question on this screen. In your own terminal: studio_lock mode, break-glass or restore")
            return True
        finally:
            asking.release()

    def _do_switch(self, asked):
        mode = asked.get("mode")
        if mode not in ("normal", "using", "paused") or person.switch()["mode"] == "glass":
            raise Refused(400, "the switch can't be turned that way now")
        person.turn(mode, None, lambda: self._person_agrees("switch"))
        return {"said": {"normal": "Agents may start jobs again.", "using": "Only small jobs start now.",
                         "paused": "Nothing new starts. What runs goes on."}[mode]}

    def _do_phone(self, asked):
        if not phone:
            raise Refused(400, "Phone link isn't in this copy of Studio Lock")
        return phone.page_asks(asked, self._person_agrees)

    def _do_break(self, asked):
        self._person_agrees("break")
        return {"said": jobs.break_glass()}

    def _do_restore(self, asked):
        self._person_agrees("restore")
        person.restore_glass()
        return {"said": "Jobs may start again."}

    def _granted(self):
        """This page load may move and resume jobs: the person said so once."""
        grant = self.headers.get("X-Studio-Lock-Grant", "")
        if grant not in self.server.grants:
            self._person_agrees("move")
            grant = secrets.token_urlsafe(24)
            self.server.grants.add(grant)
        return grant

    def _do_move(self, asked):
        grant = self._granted()
        turns.move(str(asked.get("job")), str(asked.get("before")))
        return {"grant": grant, "said": ""}

    def _do_resume(self, asked):
        grant = self._granted()
        with board.locked():
            now = board.load()
            for hold in now["holds"]:
                if hold["id"] == asked.get("job") and hold.get("paused"):
                    turns.resume(now, hold)
            board.save(now)
        return {"grant": grant, "said": ""}
