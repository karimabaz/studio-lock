"""The person's page: a small web server for this computer only, and its buttons.

It listens on 127.0.0.1 while the page is open and ends by itself half an hour after the last look. Every request needs the
key the page was opened with. The key only lets one look and ask for less; whatever gives agents more room, moves a job or
breaks the glass needs a Yes in a box on the person's own screen, so a program that finds the key gains nothing.
"""
import hmac
import http.server
import json
import os
import secrets
import threading
import time
import webbrowser

from . import board, jobs, person, process, report, store, tickets, turns

FILES = {"/": ("page.html", "text/html; charset=utf-8"), "/page.css": ("page.css", "text/css"),
         "/page.js": ("page.js", "text/javascript"), "/icon.ico": ("icon.ico", "image/x-icon")}
CLOSES_AFTER_SECONDS = 30 * 60
QUIET_AFTER_NO_SECONDS = 60
QUESTIONS = {"break": "Break the glass? This stops every job Studio Lock started, and nothing starts until you restore it.",
             "restore": "Mend the glass and let agents start jobs again?", "switch": "Give agents more room again?",
             "move": "Let the open Studio Lock page move and resume jobs? (Until you close it.)"}


def address():
    """The page's address, with its key; the server is started when it isn't running."""
    said = _running()
    if not said:
        process.start_detached(tickets.RUNNER + ["_page"], store.make_folder(store.home()), jobs.placed_environment(), None)
        until = time.monotonic() + 20
        while not said and time.monotonic() < until:
            time.sleep(0.1)
            said = _running()
    if not said:
        raise ValueError("the page didn't start")
    return "http://127.0.0.1:%d/#%s" % (said["port"], said["key"])


def show():
    """Open the page in the person's browser."""
    webbrowser.open(address())


def _running():
    said = store.read_json(store.path("page.json"))
    return said if isinstance(said, dict) and process.is_running(said.get("pid"), said.get("pid_start")) else None


def serve():
    """The server's whole life."""
    if _running():
        return
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.key, server.grants, server.used = secrets.token_urlsafe(24), set(), time.monotonic()
    server.question, server.quiet_until, server.timeout = threading.Lock(), 0.0, 5
    store.write_json(store.path("page.json"), dict(board.identity(os.getpid()), port=server.server_port, key=server.key))
    while time.monotonic() - server.used < CLOSES_AFTER_SECONDS:
        server.handle_request()
    store.remove(store.path("page.json"))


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
                            ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self' ; img-src "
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
        return 200, json.dumps(dict(report.document(), finished=report.finished(7)[:-31:-1])).encode(), "application/json"

    def _act(self):
        self._check_key()
        size = self.headers.get("Content-Length", "")
        if self.path != "/act" or not size.isdigit() or int(size) > 2000:
            raise Refused(400, "that is no request of Studio Lock's page")
        asked = json.loads(self.rfile.read(int(size)))
        act = getattr(self, "_do_%s" % asked.get("do"), None) if isinstance(asked, dict) and asked.get("do") in (
            "switch", "break", "restore", "move", "resume") else None
        if not act:
            raise Refused(400, "that is no request of Studio Lock's page")
        return 200, json.dumps(act(asked)).encode(), "application/json"

    # ------------------------------------------------------------ the buttons

    def _person_agrees(self, question):
        if not self.server.question.acquire(blocking=False):
            raise Refused(409, "Studio Lock is asking already. Look for its box on your screen")
        try:
            if time.monotonic() < self.server.quiet_until:
                raise Refused(409, "not now: the last question got no Yes. Try again in a minute")
            answer = person.says_yes(QUESTIONS[question])
            if not answer:
                self.server.quiet_until = time.monotonic() + QUIET_AFTER_NO_SECONDS
                raise Refused(403, "nothing changed" if answer is False else "nothing changed: Studio Lock can't show its "
                              "question on this screen. In your own terminal: studio_lock mode, break-glass or restore")
        finally:
            self.server.question.release()

    def _do_switch(self, asked):
        mode = asked.get("mode")
        if mode not in ("normal", "using", "paused") or person.switch()["mode"] == "glass":
            raise Refused(400, "the switch can't be turned that way now")
        if person.gives_room(mode):
            self._person_agrees("switch")
        person.set_switch(mode)
        return {"said": {"normal": "Agents may start jobs again.", "using": "Only small jobs start now.",
                         "paused": "Nothing new starts. What runs goes on."}[mode]}

    def _do_break(self, asked):
        self._person_agrees("break")
        person.break_glass()
        return {"said": "Stopped %d jobs. Nothing starts until you restore it." % jobs.stop_all()}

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
