"""Studio Lock 4, independent coverage audit: features the earlier suites tested weakly or not at all (ready-by times,
the history window, status exit codes, release by booking, the ticket list, the MCP release tool and its error
replies, the compare command). Run: python -m unittest discover tests. Each test uses a throwaway folder and pins the
machine's size and load. Three of them (a clock time out of range, a negative core count, a closed pipe) were bugs
the pre-launch audit found; they are fixed and these tests keep them fixed."""
import datetime
import json
import stat
import socket
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


def local(y, mo, d, h=0, mi=0):
    return datetime.datetime(y, mo, d, h, mi).astimezone()


class ReadyBy(Base):
    def test_clock_times_roll_to_tomorrow_and_dates_pass_through(self):
        noon = local(2026, 12, 16, 12, 0)
        with mock.patch.object(sl, "now", return_value=noon):
            same_day = sl.parse_time(sl.parse_ready_by("17:00"))
            self.assertEqual((same_day.day, same_day.hour, same_day.minute), (16, 17, 0))
            next_day = sl.parse_time(sl.parse_ready_by("09:30"))                 # already passed: tomorrow
            self.assertEqual((next_day.day, next_day.hour, next_day.minute), (17, 9, 30))
            just_now = sl.parse_time(sl.parse_ready_by("11:57"))                 # within five minutes: still today
            self.assertEqual(just_now.day, 16)
            dated = sl.parse_time(sl.parse_ready_by("2026-12-20T09:00"))
            self.assertEqual((dated.month, dated.day, dated.hour), (12, 20, 9))
            self.assertIsNone(sl.parse_ready_by(""))
            self.assertIsNone(sl.parse_ready_by(None))
            with self.assertRaises(ValueError):
                sl.parse_ready_by("soon")

    def test_a_bad_ready_by_runs_nothing_and_a_good_one_reaches_the_ticket(self):
        marker = os.path.join(self.home, "ran.txt")
        code, out = self.cli("run", "--ready-by", "nonsense", "--", *self.py("open(%r, 'w').close()" % marker))
        self.assertEqual(code, 2, out)
        self.assertIn("--ready-by takes HH:MM", out)
        self.assertFalse(os.path.exists(marker))
        code, out = self.cli("start", "--owner", "rb", "--ready-by", "23:59", "--", *self.py("pass"))
        self.assertEqual(code, 0, out)
        t = self.ticket(self.ticket_id(out))
        self.assertIn("T23:59:00", t["ready_by"])

    def test_a_clock_time_out_of_range_is_refused_not_wrapped(self):
        # 99:99 is read as 03:39 (hour and minute are taken modulo 24 and 60) instead of being refused.
        with self.assertRaises(ValueError):
            sl.parse_ready_by("99:99")


class HistoryWindow(Base):
    def rows(self, owner, days_ago):
        t = ago(days_ago * 24 * 60)
        return [{"time": t, "kind": "claimed", "owner": owner, "job": "j", "hold": owner, "waited_minutes": 0},
                {"time": t, "kind": "released", "owner": owner, "job": "j", "hold": owner, "held_minutes": 120,
                 "outcome": "ok", "type": "test"}]

    def test_days_limits_what_history_sums_up(self):
        with open(os.path.join(self.home, "history.jsonl"), "w", encoding="utf-8") as f:
            for r in self.rows("old-agent", 40) + self.rows("new-agent", 1):
                f.write(json.dumps(r) + "\n")
        code, out = self.cli("history", "--days", "7")
        self.assertEqual(code, 0, out)
        self.assertIn("new-agent", out)
        self.assertNotIn("old-agent", out)
        code, out = self.cli("history", "--days", "60")
        self.assertIn("old-agent", out)
        line = [x for x in out.splitlines() if x.strip().startswith("new-agent")][0]
        self.assertEqual(line.split()[1:3], ["1", "2.0"], line)           # one job, two hours


class StatusExit(Base):
    def test_exit_0_only_when_a_usual_job_would_fit_and_the_mode_is_normal(self):
        v3 = {"STUDIO_LOCK_V4_OWNERS": "nobody"}                           # a v3 owner's cores are booked hard
        self.assertEqual(self.cli("status")[0], 0)
        code, out = self.cli("claim", "--owner", "big", "--job", "wide", "--minutes", "30", "--pid", str(os.getpid()),
                             "--cpu", "9", "--mem", "6", env=v3)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.cli("status", env=v3)[0], 1)                 # 9 booked + a usual job's 4 > 12 shared
        self.assertEqual(json.loads(self.cli("status", "--json", env=v3)[1])["booked"]["cores"], 9)
        self.assertEqual(self.cli("release", "--owner", "big", env=v3)[0], 0)
        self.assertEqual(self.cli("status")[0], 0)
        self.assertEqual(self.cli("mode", "paused")[0], 0)                  # tightening is allowed to anyone
        self.assertEqual(self.cli("status")[0], 1)

    def test_status_shows_who_holds_a_device_and_why_one_is_down(self):
        self.cli("claim", "phone", "--owner", "holder", "--job", "install", "--minutes", "30", "--pid", str(os.getpid()))
        d = {r["name"]: r for r in json.loads(self.cli("status", "--json")[1])["resources"]}
        self.assertEqual(d["phone"]["held_by"]["owner"], "holder")
        self.cli("release", "--owner", "holder")
        self.cli("down", "phone", "--why", "cable is broken")
        d = {r["name"]: r for r in json.loads(self.cli("status", "--json")[1])["resources"]}
        self.assertIn("cable is broken", json.dumps(d["phone"]["down"]))
        self.cli("up", "phone")
        d = {r["name"]: r for r in json.loads(self.cli("status", "--json")[1])["resources"]}
        self.assertFalse(d["phone"]["down"])

    def test_a_negative_core_count_is_refused(self):
        # `run --cpu -1 -- CMD` is accepted and books 0 cores instead of being refused.
        marker = os.path.join(self.home, "ran.txt")
        code, out = self.cli("run", "--cpu", "-1", "--", *self.py("open(%r, 'w').close()" % marker))
        self.assertNotEqual(code, 0, out)
        self.assertFalse(os.path.exists(marker))

    def test_a_closed_pipe_is_no_traceback(self):
        # `status --json | head -c 1` prints a BrokenPipeError traceback.
        p = subprocess.Popen([sys.executable, SCRIPT, "status", "--json"], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=self.env, cwd=self.cwd, stdin=subprocess.DEVNULL)
        p.stdout.close()
        err = p.stderr.read().decode("utf-8", "replace")
        p.wait()
        self.assertNotIn("Traceback", err)


class ReleaseChoices(Base):
    def claims(self):
        ids = []
        for job in ("first", "second"):
            code, out = self.cli("claim", "--owner", "agent", "--job", job, "--minutes", "30", "--pid",
                                 str(os.getpid()), "--cpu", "2", "--mem", "2")
            self.assertEqual(code, 0, out)
        return [h["id"] for h in self.read_board()["holds"]]

    def test_hold_releases_only_that_booking_and_all_releases_the_rest(self):
        a, b = self.claims()
        code, out = self.cli("release", "--owner", "agent", "--hold", a)
        self.assertEqual(code, 0, out)
        self.assertEqual([h["id"] for h in self.read_board()["holds"]], [b])
        code, out = self.cli("release", "--owner", "agent", "--hold", "no-such-id")
        self.assertEqual([h["id"] for h in self.read_board()["holds"]], [b])    # a wrong id frees nothing
        code, out = self.cli("release", "--owner", "someone-else", "--hold", b)
        self.assertEqual([h["id"] for h in self.read_board()["holds"]], [b])    # nor can another owner
        self.claims()
        self.assertEqual(len(self.read_board()["holds"]), 3)
        self.assertEqual(self.cli("release", "--owner", "agent", "--all")[0], 0)
        self.assertEqual(self.read_board()["holds"], [])

    def test_release_records_the_outcome_in_the_history(self):
        a, b = self.claims()
        self.assertEqual(self.cli("release", "--owner", "agent", "--hold", a, "--outcome", "failed")[0], 0)
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        rel = [r for r in rows if r.get("kind") == "released" and r.get("hold") == a]
        self.assertEqual([r.get("outcome") for r in rel], ["failed"])


class TicketList(Base):
    def test_list_shows_recent_tickets_with_owner_and_state(self):
        code, out = self.cli("start", "--owner", "lister", "--", *self.py("print('listed')"))
        self.assertEqual(code, 0, out)
        tid = self.ticket_id(out)
        code, out = self.cli("ticket", "status", tid, "--wait", "40")
        self.assertEqual(code, 0, out)
        code, out = self.cli("ticket", "list")
        self.assertEqual(code, 0, out)
        line = [x for x in out.splitlines() if x.startswith(tid)]
        self.assertEqual(len(line), 1, out)
        self.assertIn("done", line[0])
        self.assertIn("lister", line[0])
        self.assertEqual(self.cli("ticket", "status", "tdeadbeef")[0], 2)      # an unknown ticket is exit 2
        code, out = self.cli("ticket", "list", "--json")                      # --json gives JSON, as agent-help says
        self.assertEqual(code, 0, out)
        got = [t for t in json.loads(out) if t["id"] == tid]
        self.assertEqual((len(got), got[0]["state"], got[0]["owner"]), (1, "done", "lister"))

    def test_list_is_empty_without_tickets(self):
        code, out = self.cli("ticket", "list")
        self.assertEqual((code, out.strip()), (0, ""))


class McpRelease(Base):
    def rpc(self, *msgs):
        p = subprocess.run([sys.executable, SCRIPT, "mcp"], input="\n".join(m if isinstance(m, str) else json.dumps(m)
                                                                           for m in msgs) + "\n",
                           capture_output=True, encoding="utf-8", env=self.env, cwd=self.cwd, timeout=120)
        return [json.loads(x) for x in p.stdout.splitlines()]

    def call(self, i, name, **args):
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}

    def test_the_release_tool_frees_the_owners_booking(self):
        code, out = self.cli("claim", "--owner", "mcpo", "--job", "j", "--minutes", "30", "--pid", str(os.getpid()))
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.read_board()["holds"]), 1)
        out = self.rpc(self.call(1, "release", owner="mcpo"))
        self.assertFalse(out[0]["result"]["isError"], out)
        self.assertEqual(self.read_board()["holds"], [])
        out = self.rpc(self.call(2, "status"))
        self.assertEqual(sorted(json.loads(out[0]["result"]["content"][0]["text"])),
                         ["asked_once", "booked", "machine", "mode", "running", "waiting"])

    def test_errors_get_a_reply_and_never_end_the_conversation(self):
        out = self.rpc("this is not json", {"jsonrpc": "2.0", "id": 1, "method": "nonsense"},
                       self.call(2, "no_such_tool"), self.call(3, "job_status", ticket="tdeadbeef"),
                       self.call(4, "start_job", command=[], owner="m"),
                       self.call(5, "start_job", command=["x"], minutes=9999),
                       {"jsonrpc": "2.0", "id": 6, "method": "ping"})
        self.assertEqual([o.get("id") for o in out], [None, 1, 2, 3, 4, 5, 6])
        self.assertEqual(out[0]["error"]["code"], -32700)
        self.assertEqual(out[1]["error"]["code"], -32601)
        for o in out[2:6]:
            self.assertTrue(o["result"]["isError"], o)
        self.assertIn("minutes is a number", out[5]["result"]["content"][0]["text"])
        self.assertEqual(out[6]["result"], {})
        self.assertEqual(self.tickets(), [])                                   # nothing was queued by the bad calls


class CompareCommand(Base):
    def history(self, n):
        rows, t0 = [], 600
        for i in range(n):
            start = ago(t0 - i * 20)
            rows.append({"time": start, "kind": "claimed", "owner": "o%d" % (i % 2), "job": "j%d" % i, "hold": "h%d" % i,
                         "type": "test", "cpu": 4, "mem_gb": 6, "expected_minutes": 15})
            rows.append({"time": ago(t0 - i * 20 - 15), "kind": "released", "owner": "o%d" % (i % 2), "job": "j%d" % i,
                         "hold": "h%d" % i, "held_minutes": 15, "outcome": "ok"})
        return rows

    def test_sample_day_names_four_policies_and_shares_beat_one_at_a_time(self):
        code, out = self.cli("compare", "--sample", "--json")
        self.assertEqual(code, 0, out)
        d = json.loads(out)
        self.assertEqual(list(d["results"]), list(sl.POLICIES))
        self.assertEqual(len(d["results"]), 4)
        one, shares = d["results"][sl.POLICIES[0]], d["results"][sl.POLICIES[1]]
        self.assertLess(shares["finish_minutes"], one["finish_minutes"])
        self.assertIn("not a promise", d["note"])

    def test_it_replays_the_given_history_and_says_when_there_is_none(self):
        path = os.path.join(self.home, "other-history.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for r in self.history(5):
                f.write(json.dumps(r) + "\n")
        code, out = self.cli("compare", "--history", path, "--json")
        self.assertEqual(code, 0, out)
        d = json.loads(out)
        self.assertEqual((d["jobs"], d["source"]), (5, path))
        code, out = self.cli("compare", "--history", path)
        self.assertIn("5 jobs", out)
        for pol in sl.POLICIES:
            self.assertIn(pol, out)
        code, out = self.cli("compare")                  # this home has no history file yet
        self.assertNotEqual(code, 0)
        self.assertIn("can't read", out)
        open(os.path.join(self.home, "history.jsonl"), "w").close()
        code, out = self.cli("compare")                  # an empty one: says what to try
        self.assertNotEqual(code, 0)
        self.assertIn("compare --sample", out)



class FileEnding(unittest.TestCase):
    def test_the_ending_is_where_a_restarting_studio_lock_looks(self):
        # Running Studio Locks (v3 and v4) restart onto a changed file only if its last 400 bytes hold the ending.
        with open(SCRIPT, "rb") as f:
            self.assertIn(b'if __name__ == "__main__":', f.read()[-400:])


class ReportForPrograms(Base):
    """The supported read interface for other programs: a schema number and a lasting machine id and name."""
    def report(self):
        code, out = self.cli("report")
        self.assertEqual(code, 0, out)
        return json.loads(out[:out.rindex("}") + 1])   # (cli gives standard error after it: a no-board-yet note)

    def test_the_report_has_a_schema_and_a_lasting_machine_id(self):
        a, b = self.report(), self.report()
        self.assertEqual(a["schema"], 1)
        self.assertRegex(a["machine"]["id"], r"^[0-9a-f]{32}$")
        self.assertEqual(a["machine"]["id"], b["machine"]["id"])          # made once, kept
        self.assertEqual(a["machine"]["name"], socket.gethostname())       # the computer's name by default
        mode = stat.S_IMODE(os.stat(os.path.join(self.home, "machine.json")).st_mode)
        if os.name != "nt":
            self.assertEqual(mode & 0o077, 0)                                 # this user's alone

    def test_the_person_can_name_the_machine_and_a_damaged_id_is_replaced(self):
        cfg = os.path.join(self.home, "config.json")
        with open(cfg) as f:
            c = json.load(f)
        c.setdefault("machine", {})["name"] = "  Studio PC  "
        with open(cfg, "w") as f:
            json.dump(c, f)
        self.assertEqual(self.report()["machine"]["name"], "Studio PC")
        with open(os.path.join(self.home, "machine.json"), "w") as f:
            f.write('{"id": "not-an-id"')
        got = self.report()["machine"]["id"]
        self.assertRegex(got, r"^[0-9a-f]{32}$")
        self.assertEqual(self.report()["machine"]["id"], got)

if __name__ == "__main__":
    unittest.main()
