"""The page's server, asked the way a browser, another website and a program with the key would ask it."""
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from unittest import mock

from helpers import PROGRAM, PYTHON, SLEEP, OwnFolder, python

from studiolock import cli, jobs, page, person, process, report, store, turns


class Served(OwnFolder):
    """A page's server in this process, with `answer` as what the person clicks: no test opens a real box."""

    def setUp(self):
        super().setUp()
        self.answer = True
        self.questions = []
        for patch in (mock.patch.object(person, "says_yes", lambda question: self.questions.append(question) or self.answer),
                      mock.patch.object(page, "phone", None)):      # test_phone.py has the page with it
            patch.start()
            self.addCleanup(patch.stop)
        self.serve_page()
        self.said = self.until(lambda: store.read_json(self.path("page.json")))
        self.here = "127.0.0.1:%d" % self.said["port"]

    def ask(self, path="/status", body=None, **headers):
        """(HTTP status, headers, the answer)."""
        sent = {"Host": self.here, "X-Studio-Lock-Key": self.said["key"], "Origin": "http://" + self.here}
        sent.update({name.replace("_", "-"): value for name, value in headers.items()})
        connection = http.client.HTTPConnection("127.0.0.1", self.said["port"], timeout=30)
        connection.request("POST" if body is not None else "GET", path, body if body is None or isinstance(body, bytes) else
                           json.dumps(body), sent)
        answer = connection.getresponse()
        text = answer.read()
        connection.close()
        return answer.status, answer.headers, json.loads(text) if "json" in answer.headers["Content-Type"] else text


class Page(Served):
    def two_waiting(self):
        self.popen("run", "phone", "--job", "holder", "--", *python(SLEEP, 60))
        self.until(lambda: self.board()["holds"])
        for name in ("one", "two"):
            self.popen("run", "phone", "--job", name, "--wait", 5, "--", *python("pass"))
            self.until(lambda: any(ask["job"] == name for ask in self.board()["queue"]))
        return [one["name"] for one in self.ask()[2]["waiting"]]

    def test_it_shows_what_runs_and_its_own_files(self):
        self.popen("run", "phone", "--job", "<b>bold</b>", "--", *python(SLEEP, 30))
        self.until(lambda: self.board()["holds"])
        code, _, now = self.ask()
        self.assertEqual((code, now["running"][0]["job"], now["schema"]), (200, "<b>bold</b>", 1))
        for name, words in (("/", b"Studio Lock"), ("/page.js", b"textContent"), ("/page.css", b"--paper")):
            code, headers, text = self.ask(name, X_Studio_Lock_Key="")
            self.assertEqual(code, 200)
            self.assertIn(words, text)
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
            self.assertNotIn(self.said["key"].encode(), text)
        self.assertNotIn(b"innerHTML", self.ask("/page.js")[2])

    def test_nobody_else_gets_in(self):
        self.assertEqual(self.ask(X_Studio_Lock_Key="wrong")[0], 403)
        self.assertEqual(self.ask(Host="evil.example")[0], 403)
        self.assertEqual(self.ask("/", Host="localhost")[0], 403)
        paused = {"do": "switch", "mode": "paused"}
        self.assertEqual(self.ask("/act", paused, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.ask("/act", paused, X_Studio_Lock_Key="")[0], 403)
        self.assertEqual(self.ask("/../store.py")[0], 404)
        for body in (b"[]", b"{", b"x" * 3000, {"do": "_check_key"}, {"do": "switch", "mode": "glass"}, {"do": "switch"}):
            self.assertGreaterEqual(self.ask("/act", body)[0], 400, body)
        self.assertEqual(person.switch()["mode"], "normal")

    def test_asking_for_less_needs_nobody_and_giving_room_needs_a_yes(self):
        self.assertEqual(self.ask("/act", {"do": "switch", "mode": "paused"})[0], 200)
        self.assertEqual((person.switch()["mode"], self.questions), ("paused", []))
        self.answer = False
        self.assertEqual(self.ask("/act", {"do": "switch", "mode": "normal"})[0], 403)
        self.assertEqual((person.switch()["mode"], len(self.questions)), ("paused", 1))
        self.answer = True                              # after a No, no new question for a minute
        self.assertEqual(self.ask("/act", {"do": "switch", "mode": "normal"})[0], 409)
        self.assertEqual((person.switch()["mode"], len(self.questions)), ("paused", 1))

    def test_moving_asks_once_for_this_page_only(self):
        one, two = self.two_waiting()
        code, _, said = self.ask("/act", {"do": "move", "job": two, "before": one})
        self.assertEqual(code, 200)
        self.assertEqual([ask["name"] for ask in self.ask()[2]["waiting"]], [two, one])
        self.assertEqual(self.ask("/act", {"do": "move", "job": one, "before": two},
                                  X_Studio_Lock_Grant=said["grant"])[0], 200)
        self.assertEqual([ask["name"] for ask in self.ask()[2]["waiting"]], [one, two])
        self.assertEqual(len(self.questions), 1)
        self.answer = None
        self.assertEqual(self.ask("/act", {"do": "move", "job": two, "before": one}, X_Studio_Lock_Grant="made up")[0], 403)
        self.assertEqual([ask["name"] for ask in self.ask()[2]["waiting"]], [one, two])

    def test_breaking_the_glass_stops_everything_until_it_is_restored(self):
        self.two_waiting()
        code, out = self.sl("start", "phone", "--json", "--", *python("pass"))
        ticket = json.loads(out)["ticket"]
        pid = self.until(lambda: self.board()["holds"][0].get("job_pid"))
        waiting = [child for child in self.started if child.poll() is None][1:]
        self.assertEqual(self.ask("/act", {"do": "break"})[0], 200)
        self.until(lambda: not process.is_running(pid))
        self.until(lambda: not self.board()["holds"] and not self.board()["queue"], what="something is left on the board")
        self.assertEqual([child.wait(20) for child in waiting], [75, 75])
        self.until(lambda: "was stopped" in self.sl("ticket", "status", ticket)[1], what="its runner still waits")
        self.assertEqual(self.history()[-1]["outcome"], "stopped")
        self.assertEqual(self.sl("run", "--wait", 0, "--", *python("pass"))[0], 75)
        self.assertEqual(self.ask("/act", {"do": "switch", "mode": "normal"})[0], 400)
        self.assertEqual(self.ask("/act", {"do": "restore"})[0], 200)
        self.assertEqual(self.sl("run", "--wait", 0, "--", *python("pass"))[0], 0)


class Server(OwnFolder):
    def test_it_starts_without_looking_up_the_computers_name(self):
        """That took 35 seconds on a Mac, longer than anyone waits for the page."""
        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError("it asked for the name")):
            server = page._new_server()
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_port, store.read_json(self.path("page.json"))["port"])

    def test_of_two_that_start_together_one_serves_and_only_it_takes_its_file_away(self):
        with mock.patch.object(page, "CLOSES_AFTER_SECONDS", 0):
            page.serve()
            self.assertFalse(os.path.exists(self.path("page.json")))

            def another_took_over(server):
                server.socket.close()
                store.write_json(self.path("page.json"), {"key": "another's"})
            with mock.patch.object(page.Server, "server_close", another_took_over):
                page.serve()
        self.assertEqual(store.read_json(self.path("page.json")), {"key": "another's"})
        os.remove(self.path("page.json"))
        both = [self.popen("_page") for _ in range(2)]
        self.until(lambda: any(one.poll() is not None for one in both))
        self.assertEqual(sorted(one.poll() is None for one in both), [False, True])

    def test_nobody_else_can_listen_on_its_port(self):
        with page.Server(("127.0.0.1", 0), page.Handler) as server, socket.socket() as other:
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with self.assertRaises(OSError):
                other.bind(("127.0.0.1", server.server_port))


class Emergency(Served):
    """Breaking the glass waits for no other question."""

    def test_right_after_a_no(self):
        self.answer = False
        self.ask("/act", {"do": "restore"})
        self.ask("/act", {"do": "break"})               # a No to this one makes no quiet minute either
        self.answer = True
        self.assertEqual(self.ask("/act", {"do": "break"})[0], 200)
        self.assertEqual(person.switch()["mode"], "glass")

    def test_while_another_question_is_open(self):
        shown, close = threading.Event(), threading.Event()

        def box(question):
            if question == person.QUESTIONS["break"]:
                return True
            shown.set()
            return not close.wait(30)
        with mock.patch.object(person, "says_yes", box):
            other = threading.Thread(target=self.ask, args=("/act", {"do": "move"}))
            other.start()
            self.assertTrue(shown.wait(10))
            self.assertEqual(self.ask("/act", {"do": "restore"})[0], 409)
            self.assertEqual(self.ask("/act", {"do": "break"})[0], 200)
            close.set()
            other.join()
        self.assertEqual(person.switch()["mode"], "glass")


class Glass(OwnFolder):
    def test_a_full_disk_keeps_no_job_from_being_stopped(self):
        run = self.popen("run", "--", *python(SLEEP, 60))
        pid = self.until(lambda: next((hold.get("job_pid") for hold in self.board()["holds"]), None))
        with mock.patch.object(store, "create", side_effect=OSError(28, "No space left on device")):
            said = jobs.break_glass()
        self.assertFalse(process.is_running(pid))
        for words in ("Stopped 1 jobs", "No space left on device", "new jobs may still start"):
            self.assertIn(words, said)
        self.assertEqual(run.wait(20), 1 if os.name == "nt" else 143)

    def test_a_job_that_starts_just_as_the_glass_breaks_never_runs(self):
        command = python(SLEEP, 60)
        booking = jobs.wait_for_turn(jobs.ask_for("x", "job", [], command), 5)
        person.break_glass()                            # after its turn came, before its process was on the board
        with mock.patch.object(jobs, "_pass_signals_on"), self.assertRaisesRegex(jobs.NotNow, "broke the glass"):
            jobs.run(booking, command)
        self.assertEqual(self.board()["holds"], [])


class Switch(OwnFolder):
    def test_the_report_says_since_when_the_glass_is_broken(self):
        self.assertIsNone(report.document()["lockdown"])
        person.break_glass()
        self.assertLess(store.seconds_since(report.document()["lockdown"]["since"]), 10)

    def test_only_what_lets_nothing_start_sooner_needs_no_yes(self):
        """Every pair of modes, each without an end, ending in one hour or in two."""
        ends, strict = (None, 1, 2), {"normal": 0, "using": 1, "paused": 2}
        for old in strict:
            for old_end in ends:
                for new in strict:
                    for new_end in ends:
                        person.turn("normal", None, lambda: True)
                        person.turn(old, old_end, lambda: True)
                        asked = []
                        turned = person.turn(new, new_end, lambda: asked.append(1))
                        shorter = new != "normal" and (new_end or 99) < (old_end or 99)
                        sooner = old != "normal" and (strict[new] < strict[old] or shorter)
                        case = "%s for %s to %s for %s" % (old, old_end, new, new_end)
                        self.assertEqual((bool(asked), turned), (sooner, not sooner), case)
                        self.assertEqual(person.switch()["mode"], old if sooner else new, case)

    def test_hours_that_are_no_time_are_refused(self):
        for hours in ("0", "-1", "nan", "inf", "1e300"):
            self.assertEqual(self.sl("mode", "using", "--hours", hours)[0], 2, hours)
        self.assertEqual(person.switch()["mode"], "normal")

    @unittest.skipIf(os.name == "nt", "there the question would open on a real screen")
    def test_a_pause_can_not_be_replaced_by_one_that_runs_out(self):
        self.sl("mode", "paused")
        for words in (("mode", "paused", "--hours", "0.0001"), ("mode", "using"), ("mode", "normal")):
            self.assertEqual(self.sl(*words)[0], 1, words)
        self.assertEqual((person.switch()["mode"], person.switch()["until"]), ("paused", None))


class Commands(OwnFolder):
    def test_the_page_starts_by_itself_and_only_once(self):
        first, second = (self.sl("page", "--address")[1].strip() for _ in range(2))
        self.assertRegex(first, r"^http://127\.0\.0\.1:\d+/#\S{20,}$")
        self.assertEqual(first, second)
        process.stop({store.read_json(self.path("page.json"))["pid"]: store.read_json(self.path("page.json"))["pid_start"]})

    def test_a_page_that_a_job_opens_is_no_part_of_that_job(self):
        code = "import subprocess, sys, time; subprocess.call(sys.argv[2:]); open(sys.argv[1], 'w').close(); time.sleep(60)"
        self.popen("run", "--", *python(code, self.path("opened"), PYTHON, PROGRAM, "page", "--address"))
        self.until(lambda: os.path.exists(self.path("opened")))
        said = store.read_json(self.path("page.json"))
        found = turns.processes(self.board()["holds"][0])
        process.stop(found)
        self.assertGreater(len(found), 0)
        self.assertNotIn(said["pid"], found)
        self.assertTrue(process.is_running(said["pid"], said["pid_start"]))
        process.stop({said["pid"]: said["pid_start"]})

    def test_mode_with_nothing_after_it_says_what_the_switch_is_on(self):
        for mode, hours, words in (("normal", None, "is on normal."), ("using", 2, "is on using until 20"),
                                   ("paused", None, "is on paused.")):
            person.turn(mode, hours, lambda: True)
            code, out = self.sl("mode")
            self.assertEqual(code, 0)
            self.assertIn(words, out)
            self.assertEqual(person.switch()["mode"], mode)
        person.break_glass()
        self.assertIn("the glass is broken", self.sl("mode")[1])

    def test_the_old_pages_shortcuts_open_this_page(self):
        for words in (["dashboard", "--open"], ["dashboard", "--open", "--reorder"]):
            with mock.patch.object(page, "show") as show:
                self.assertEqual(cli.main(words), 0)
            show.assert_called_once_with()

    @unittest.skipUnless(sys.platform == "darwin", "the Mac's own question box")
    def test_the_macs_box_is_a_sound_script(self):
        """Only translated, never run: no test opens a real box."""
        done = subprocess.run(["/usr/bin/osacompile", "-o", self.path("box.scpt"), "-e", person.MAC_BOX], stderr=subprocess.PIPE)
        self.assertEqual((done.returncode, done.stderr), (0, b""))

    def test_a_typed_yes_counts_on_linux_only(self):
        """An agent can make a terminal of its own and type into it; Windows and the Mac always have a screen to ask on."""
        person.set_switch("paused")
        for system, mode in (("win32", "paused"), ("darwin", "paused"), ("linux", "normal")):
            with mock.patch.object(person, "says_yes", return_value=None), mock.patch("builtins.input", return_value="yes"), \
                    mock.patch.object(cli, "sys", mock.Mock(platform=system)), mock.patch.object(cli, "say"):
                cli.mode(mock.Mock(mode="normal", hours=None), [])
            self.assertEqual(person.switch()["mode"], mode, system)

    def test_an_agent_can_not_give_itself_room(self):
        self.assertEqual(self.sl("mode", "paused")[0], 0)
        if os.name != "nt":                             # there the question would open on a real screen
            for words in (("restore",), ("break-glass",)):
                code, out = self.sl(*words)
                self.assertEqual(code, 1)
                self.assertIn("only the person", out)
        self.assertEqual(person.switch()["mode"], "paused")


if __name__ == "__main__":
    unittest.main()
