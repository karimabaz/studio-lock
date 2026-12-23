"""Studio Lock 4, sandboxes (round A): the private folder for the person's own files, and setup adding only Studio
Lock's shared folder to Codex's and Claude Code's sandboxes, with an undo that cuts exactly that. Run: python -m
unittest discover tests. Every test uses throwaway folders; nothing runs outside them."""
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
from test_v4_m5_setup import SetupBase, tree, tree_home  # noqa: E402


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PrivateFolder(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": self.home})
        p.start()
        self.addCleanup(p.stop)
        for k in ("STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY", "STUDIO_LOCK_OWNER_FILE"):
            os.environ.pop(k, None)
        self.private = self.home + "-private"

    def old(self, name, data):
        with open(os.path.join(self.home, name), "w", encoding="utf-8") as f:
            f.write(data)

    def test_it_sits_beside_the_board_folder_never_inside_it(self):
        self.assertEqual(sl.private_dir(), self.private)
        kit = os.path.join(self.home, "B7Dev")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_BOARD": os.path.join(kit, "studio_board.json")}):
            self.assertEqual(sl.private_dir(), kit + "-private")      # the kit's C:\B7Dev: C:\B7Dev-private
        self.assertFalse(sl._inside(sl.private_dir(), self.home))

    def test_the_persons_files_move_in_once_and_the_old_places_are_never_read_again(self):
        for name in ("person.key", "priorities.json", "lockdown.json", "phones.json", "owner-file.json",
                     "audit.jsonl", "dashboard-settings.json", "mode.json"):
            self.old(name, '{"from": "%s"}' % name)
        self.assertFalse(os.path.isdir(self.private))
        self.assertEqual(sl.person_path("lockdown.json"), os.path.join(self.private, "lockdown.json"))
        for name in ("person.key", "priorities.json", "lockdown.json", "phones.json", "owner-file.json",
                     "audit.jsonl", "dashboard-settings.json"):
            with open(os.path.join(self.private, name), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"from": name})
            self.assertFalse(os.path.exists(os.path.join(self.home, name)), name)   # moved, not copied
        self.assertTrue(os.path.exists(os.path.join(self.home, "mode.json")))       # copied: it stays, stricter-only
        with open(os.path.join(self.private, "mode.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"from": "mode.json"})
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.private).st_mode), 0o700)
        self.old("lockdown.json", '{"since": "2026-01-01T00:00:00+00:00"}')          # planted in the shared folder
        os.remove(os.path.join(self.private, "lockdown.json"))
        self.assertFalse(sl.lockdown())                                               # never read again
        self.assertFalse(sl.migrate_private())                                        # once only

    def test_before_the_private_folder_exists_the_old_places_still_count(self):
        sl._PRIVATE_TRIED.add(self.private)            # as in a sandbox that can't make it
        self.addCleanup(sl._PRIVATE_TRIED.discard, self.private)
        with mock.patch.object(sl, "migrate_private", lambda: False):
            sl.write_json(os.path.join(self.home, "lockdown.json"), {"since": sl.iso(), "by": "the person"})
            self.assertTrue(sl.lockdown())
            self.assertEqual(sl.person_path("person.key"), os.path.join(self.home, "person.key"))

    def test_a_forged_switch_in_the_shared_folder_only_ever_tightens(self):
        sl.set_mode("paused")
        self.assertEqual(sl.mode_now()["mode"], "paused")
        sl.write_json(os.path.join(self.home, "mode.json"), {"mode": "normal"})       # an agent loosens it: no
        self.assertEqual(sl.mode_now()["mode"], "paused")
        sl.set_mode("normal")
        sl.write_json(os.path.join(self.home, "mode.json"), {"mode": "using"})        # asks for less: counts
        self.assertEqual(sl.mode_now()["mode"], "using")

    def test_settings_signed_with_a_key_read_from_the_shared_folder_do_not_count(self):
        sl.save_priorities({"mode": "my-order"})
        self.assertEqual(sl.load_priorities()["data"], {"mode": "my-order"})
        planted = os.path.join(self.home, "priorities.json")                          # where an agent may write
        sl.write_json(planted, {"data": {"mode": "auto"}, "sig": "0" * 64})
        self.assertEqual(sl.load_priorities()["data"], {"mode": "my-order"})          # only the private one counts

    def test_an_agent_that_cant_write_the_private_folder_still_asks_for_less(self):
        sl.private_ready()
        real = sl.replace_retry

        def no_private(tmp, dest):
            if sl._inside(dest, self.private):
                raise PermissionError(13, "Permission denied", dest)
            return real(tmp, dest)
        failed = []
        with mock.patch.object(sl, "replace_retry", no_private):
            sl.set_mode("paused", failed=failed)
        self.assertEqual([os.path.dirname(p) for p, _ in failed], [self.private])
        self.assertEqual(sl.mode_now()["mode"], "paused")                             # the shared file counts

    def test_an_audit_line_from_a_sandbox_goes_beside_the_board(self):
        sl.private_ready()
        real = os.open

        def no_private(p, *a, **k):
            if sl._inside(p, self.private):
                raise PermissionError(13, "Permission denied", p)
            return real(p, *a, **k)
        opens = sl._win_append_fd                       # (rows are opened this way on Windows)
        with mock.patch.object(sl.os, "open", no_private), mock.patch.object(
                sl, "_win_append_fd", lambda p: no_private(p, os.O_RDONLY) if sl._inside(p, self.private) else opens(p)):
            sl.audit("test", "from a sandbox")
        with open(os.path.join(self.home, "audit.jsonl"), encoding="utf-8") as f:
            self.assertEqual(json.loads(f.readline())["what"], "from a sandbox")

    def test_a_person_only_write_from_a_sandbox_says_so_in_words(self):
        target = os.path.join(sl.private_dir(), "phones.json")

        def denied(argv=None):
            raise PermissionError(13, "Permission denied", target)
        err = io.StringIO()
        with mock.patch.object(sl, "main", denied), mock.patch("sys.stderr", err):
            self.assertEqual(sl.main_quiet_pipe(), 1)
        self.assertIn("is the person's own", err.getvalue())
        self.assertIn("own terminal", err.getvalue())

    def test_the_service_settings_live_in_the_private_folder(self):
        self.assertEqual(sl.service_env_file(), os.path.join(self.private, "service-env.json"))
        old = os.path.join(self.home, "service-env.json")
        sl.write_json(old, {"env": {}})
        plan = sl.service_plan(sl.service_env_file())
        with mock.patch.object(sl, "service_run_commands", lambda cmds: []), \
                mock.patch.object(sl, "service_plan", lambda *a, **k: dict(plan, file=os.path.join(
                    self.home, "unit"))):
            sl.service_install(dict(plan, file=os.path.join(self.home, "unit")), sl.service_env_file())
        self.assertFalse(os.path.exists(old))                                          # the shared copy is gone
        self.assertTrue(os.path.exists(sl.service_env_file()))
        self.assertIn(sl.service_env_file(), plan["text"] if os.name != "nt" else plan["arguments"])

    @unittest.skipIf(os.name == "nt", "the boot line's restart path off Windows")
    def test_without_a_private_folder_no_compiled_copy_is_kept_anywhere(self):
        d = os.path.join(self.home, "code")
        os.makedirs(d)
        p = os.path.join(d, "probe_boot.py")
        with open(p, "w") as f:
            f.write("import json, sys\nprint(json.dumps(sys.argv))\n")
        env = dict(os.environ, STUDIO_LOCK_HOME=self.home)
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        r = subprocess.run(sl.self_command(["x"], script=p), capture_output=True, text=True, env=env, cwd=d)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.private))
        self.assertFalse(os.path.exists(os.path.join(self.home, "pycache")))
        self.assertEqual(sorted(os.listdir(d)), ["probe_boot.py"])

    def test_the_persons_guard_allow_lives_in_the_private_folder_not_on_the_board(self):
        item = {"hold": "h1", "owner": "a", "job": "j", "ticket": None, "ask": False}
        a = mock.Mock(action="allow", id="h1")
        with mock.patch.object(sl, "guard_status", lambda: {"paused": [item]}), \
                mock.patch.object(sl, "person_confirms", lambda *x, **k: (True, None)), \
                mock.patch.object(sl, "mark_paused", lambda *x: None), \
                mock.patch.object(sl, "load_board", lambda: {"holds": [{"id": "h1"}], "queue": []}), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(sl.guard_command(a), 0)
        self.assertEqual(sl.guard_allowed(), {"h1"})
        with open(os.path.join(self.private, "guard-allow.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"holds": ["h1"]})
        with open(sl.__file__, encoding="utf-8") as f:
            self.assertNotIn('and not h.get("guard_allow")', f.read())        # a flag on the board counts for nothing

    def test_another_users_process_is_never_taken_for_gone(self):
        with mock.patch.object(sl, "pid_alive", lambda pid: True), mock.patch.object(sl, "pid_start",
                                                                                   lambda pid: None):
            self.assertIsNone(sl.proc_gone(4242, "2026-12-17T00:00:00"))   # Codex's sandbox user: kept


ROOT_HOME = "/home/u/.studio-lock" if os.name != "nt" else "C:\\Users\\u\\.studio-lock"
KIT = "/k/B7Dev" if os.name != "nt" else "C:\\B7Dev"


class OursRoots(unittest.TestCase):
    """Undo takes out only what the hints name and what is Studio Lock's own now: these stand in for its folders."""
    def setUp(self):
        p = mock.patch.object(sl, "setup_sandbox_roots", lambda check=True: ([ROOT_HOME, KIT], None))
        p.start()
        self.addCleanup(p.stop)


class CodexConfig(OursRoots):
    """setup's edit of Codex's config.toml: only the shared folder goes in, and undo cuts exactly that."""
    cases = {
        "no file": "",
        "comments": "# my codex\nmodel = \"o5\"  # fast\napproval_policy = \"on-request\"\n\n[tui]\ntheme = 'dark'\n",
        "crlf": "sandbox_mode = \"workspace-write\"\r\n[sandbox_workspace_write]\r\nnetwork_access = true\r\n",
        "existing array": "sandbox_mode = \"workspace-write\"\n[sandbox_workspace_write]\n"
                          "writable_roots = [\"/a\", '/b'] # mine\nnetwork_access = false\n",
        "multi-line array": "[sandbox_workspace_write]\r\nwritable_roots = [\r\n  \"/a\", # one\r\n  \"/b\",\r\n]\r\n",
        "empty array": "[sandbox_workspace_write]\nwritable_roots = []\n",
        "existing table": "[sandbox_workspace_write]\nexclude_slash_tmp = true\n\n[tui]\ntheme = \"dark\"\n",
        "no final line break": "model = \"o5\"",
        "table at the end": "[sandbox_workspace_write]",
        "a profile": "default_permissions = \"dev\"\n[permissions.dev]\nextends = \":workspace\"\n"
                     "[permissions.dev.filesystem]\n\"~/x\" = \"read\"\n",
        "a profile without its table": "default_permissions = \"dev\"\n[permissions.dev]\nextends = \":workspace\"\n",
        "a look-alike in a string": "instructions = \"\"\"\n[sandbox_workspace_write]\nwritable_roots = []\n\"\"\"\n",
    }

    def test_add_then_undo_is_byte_for_byte_in_every_shape(self):
        for name, text in self.cases.items():
            with self.subTest(name):
                new, changes, hints, note = sl.codex_toml_add(text, [ROOT_HOME, KIT])
                self.assertIsNone(note)
                self.assertNotEqual(new, text)
                self.assertEqual(sl.toml_statements(new)[0]["kind"] in ("key", "table"), True)
                for line in text.splitlines():                                  # nothing of theirs changed
                    if "writable_roots" not in line:
                        self.assertIn(line, new)
                for k in ("sandbox_mode", "approval_policy", "default_permissions", "network_access"):
                    self.assertEqual(new.count(k), text.count(k), k)          # no other key is touched
                back, exact = sl.codex_toml_remove(new, hints, sha(text))
                self.assertEqual(back, text)
                self.assertTrue(exact)
                again, changes, _, note = sl.codex_toml_add(new, [ROOT_HOME, KIT])
                self.assertEqual((again, changes), (new, []))                  # already there: nothing to do

    def test_both_folders_land_where_codex_reads_them(self):
        new = sl.codex_toml_add(self.cases["existing array"], [ROOT_HOME])[0]
        st = [s for s in sl.toml_statements(new) if s["path"] == ("sandbox_workspace_write", "writable_roots")]
        arr = sl.toml_array(new, *st[0]["value"])
        self.assertEqual([v for _, _, v in arr["items"]], ["/a", "/b", ROOT_HOME])
        new = sl.codex_toml_add(self.cases["a profile"], [ROOT_HOME])[0]
        st = [s for s in sl.toml_statements(new) if s["path"] == ("permissions", "dev", "filesystem", ROOT_HOME)]
        self.assertEqual(new[st[0]["value"][0]:st[0]["value"][1]], '"write"')
        new = sl.codex_toml_add(self.cases["a look-alike in a string"], [ROOT_HOME])[0]
        self.assertTrue(new.startswith(self.cases["a look-alike in a string"]))   # a real table, after the string

    def test_what_studio_lock_wont_edit_gets_words_not_a_change(self):
        for text, words in (("default_permissions = \":workspace\"\n", "built-in :workspace"),
                            ("sandbox_workspace_write.writable_roots = [\"/a\"]\n", "dotted key"),
                            ("sandbox_workspace_write = { writable_roots = [] }\n", "inline"),
                            ("[sandbox_workspace_write]\nwritable_roots = \"/a\"\n", "plain list")):
            new, changes, hints, note = sl.codex_toml_add(text, [ROOT_HOME])
            self.assertEqual((new, changes), (text, []))
            self.assertIn(words, note)
        self.assertEqual(sl.codex_toml_add("default_permissions = \":danger-full-access\"\n", [ROOT_HOME])[1:],
                         ([], [], None))                                     # every folder is writable already
        with self.assertRaises(ValueError):
            sl.codex_toml_add("x = \"never ends\n", [ROOT_HOME])

    def test_a_folder_the_person_listed_is_theirs(self):
        text = "[sandbox_workspace_write]\nwritable_roots = [%s]\n" % sl.toml_str(ROOT_HOME)
        self.assertEqual(sl.codex_toml_add(text, [ROOT_HOME])[1], [])
        text = "default_permissions = \"dev\"\n[permissions.dev.filesystem]\n%s = \"deny\"\n" % sl.toml_str(ROOT_HOME)
        self.assertEqual(sl.codex_toml_add(text, [ROOT_HOME])[1], [])        # their deny stays a deny

    def test_a_key_someone_put_under_setups_table_keeps_the_table(self):
        new, _, hints, _ = sl.codex_toml_add("model = \"o5\"\n", [ROOT_HOME])
        new += "network_access = true\n"
        back, exact = sl.codex_toml_remove(new, hints)
        self.assertIn("[sandbox_workspace_write]", back)
        self.assertIn("network_access = true", back)
        self.assertNotIn(ROOT_HOME, back)
        self.assertFalse(exact)

    def test_the_windows_sandbox_mode_is_read(self):
        self.assertEqual(sl.codex_windows_sandbox("[windows]\nsandbox = \"elevated\"\n"), "elevated")
        self.assertEqual(sl.codex_windows_sandbox("windows.sandbox = 'mxc'\n"), "mxc")
        self.assertIsNone(sl.codex_windows_sandbox("model = 'x'\n"))


class ClaudeSettings(OursRoots):
    def test_allow_write_goes_in_and_comes_out_exactly(self):
        for text in ('{}\n', '{\n  "model": "x",\n  "sandbox": {\n    "enabled": true\n  }\n}\n',
                     '{"sandbox":{"filesystem":{"allowWrite":["/tmp/b"]}}}',
                     '{\r\n\t"sandbox": {"filesystem": {"allowWrite": []}}\r\n}\r\n'):
            with self.subTest(text):
                new, spans, hints = sl.setup_sandbox_json_add(text, [ROOT_HOME])
                self.assertIn(ROOT_HOME, json.loads(new)["sandbox"]["filesystem"]["allowWrite"])
                self.assertEqual(sl.setup_strip("claude-hooks", new, sha(text), False, hints)[:2], (text, True))
        new, spans, hints = sl.setup_sandbox_json_add('{"sandbox":{"filesystem":{"allowWrite":["%s"]}}}' %
                                                      ROOT_HOME.replace("\\", "\\\\"), [ROOT_HOME])
        self.assertEqual(spans, [])                                          # listed already


class SandboxSetupBase(SetupBase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(sl, "setup_sandbox_prepare", sl._real_sandbox_prepare)
        p.start()
        self.addCleanup(p.stop)


class SetupSandboxes(SandboxSetupBase):
    def roots(self):
        return [self.sl_home]

    def test_setup_adds_the_shared_folder_and_undo_puts_both_files_back(self):
        if os.name == "nt":
            self.skipTest("Claude Code's sandbox runs on macOS, Linux and WSL2 only")
        toml = "# mine\r\nmodel = \"o5\"\r\nsandbox_mode = \"workspace-write\"\r\n[sandbox_workspace_write]\r\n" \
               "writable_roots = [\"/opt/x\"]\r\n"
        settings = '{\n  "model": "x",\n  "sandbox": {\n    "enabled": true\n  }\n}\n'
        self.write(self.h(".codex", "config.toml"), toml)
        self.write(self.h(".claude", "settings.json"), settings)
        before = tree_home(self.home)
        code, out = self.run_setup(tools=["codex", "claude"], yes=True)
        self.assertEqual(code, 0, out)
        got = self.read(self.h(".codex", "config.toml"))
        self.assertIn('writable_roots = ["/opt/x", %s]' % sl.toml_str(self.sl_home), got)
        self.assertEqual(got.replace(", %s" % sl.toml_str(self.sl_home), ""), toml)
        s = json.loads(self.read(self.h(".claude", "settings.json")))
        deny = sl.claude_deny_folders()
        self.assertEqual(deny[0], sl.private_dir())
        self.assertIn(os.path.dirname(sl._real_script()), deny)                 # what hooks and the service run
        self.assertEqual(s["sandbox"], {"enabled": True, "filesystem": {
            "allowWrite": self.roots(), "denyWrite": deny,
            "denyRead": [os.path.join(sl.private_dir(), "person.key")]}})
        self.assertEqual(s["permissions"], {"deny": [sl.claude_deny_rule(d) for d in deny]})
        self.assertTrue(os.path.isdir(self.sl_home + "-private"))                 # made before any sandbox may write
        self.assertIn("Sandboxes that may now write Studio Lock's shared folder (Claude Code, Codex)", out)
        self.assertIn("studio_lock status", out)
        self.assertNotIn("add a stdio server", out)
        code, out = self.run_setup(undo=True, yes=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(tree_home(self.home), before)

    def test_no_config_at_all_is_made_and_taken_away(self):
        os.makedirs(self.h(".codex"))
        code, out = self.run_setup(tools=["codex"], yes=True)
        self.assertEqual(code, 0, out)
        self.assertIn(sl.toml_str(self.sl_home), self.read(self.h(".codex", "config.toml")))
        os.remove(os.path.join(sl.setup_dir(), "manifest.json"))                # even with the record lost
        code, out = self.run_setup(undo=True, yes=True)
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(self.h(".codex", "config.toml")) and
                         sl.SETUP_MARK in self.read(self.h(".codex", "config.toml")))

    def test_a_dry_run_shows_the_change_and_makes_no_private_folder(self):
        code, out = self.run_setup(tools=["codex"], dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("writable_roots", out)
        self.assertFalse(os.path.exists(self.sl_home + "-private"))
        self.assertFalse(os.path.exists(self.h(".codex", "config.toml")))

    def test_a_shared_folder_that_holds_too_much_is_refused(self):
        for env, words in (({"STUDIO_LOCK_HOME": self.home}, "whole home folder"),
                           ({"STUDIO_LOCK_HOME": os.path.join(self.root, "x", "sl"),
                             "STUDIO_LOCK_HISTORY": os.path.join(self.root, "x", "h.jsonl")}, "private folder")):
            with self.subTest(words), mock.patch.dict(os.environ, env):
                code, out = self.run_setup(tools=["codex"], yes=True, service=False)
                self.assertEqual(code, 0, out)
                self.assertIn("no folder was added to the agents' sandboxes", out)
                self.assertIn(words, out)
                self.assertFalse(os.path.exists(self.h(".codex", "config.toml")))
        with mock.patch.object(sl, "_real_script", lambda: os.path.join(self.sl_home, "studio_lock.py")):
            roots, why = sl.setup_sandbox_roots()
        self.assertEqual(roots, [])
        self.assertIn("studio_lock.py", why)

    def test_the_kits_folders_are_shared_and_its_private_folder_is_beside_them(self):
        kit = os.path.join(self.root, "B7Dev")
        os.makedirs(kit)
        env = {"STUDIO_LOCK_BOARD": os.path.join(kit, "studio_board.json"),
               "STUDIO_LOCK_HISTORY": os.path.join(kit, "studio_history.jsonl"),
               "STUDIO_LOCK_OWNER_FILE": os.path.join(kit, "studio_owner.json")}
        with mock.patch.dict(os.environ, env):
            roots, why = sl.setup_sandbox_roots()
            self.assertIsNone(why)
            self.assertEqual(roots, [self.sl_home, kit])
            self.assertEqual(sl.private_dir(), kit + "-private")
            sl.set_mode("paused")
            with open(os.path.join(kit, "studio_owner.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["mode"], "paused")                 # v3 agents still read the switch
            self.assertEqual(sorted(os.listdir(kit)), ["studio_history.jsonl", "studio_owner.json"])

    def test_codexs_elevated_windows_sandbox_gets_a_note(self):
        self.write(self.h(".codex", "config.toml"), "[windows]\nsandbox = \"elevated\"\n")
        with mock.patch.object(sl, "IS_WIN", True):
            notes = sl.setup_sandbox_prepare(["codex"], dry_run=True)
        self.assertTrue(any("elevated" in n and "not verified" in n for n in notes), notes)
        with mock.patch.object(sl, "IS_WIN", False):                             # only on Windows
            self.assertFalse(any("elevated" in n for n in sl.setup_sandbox_prepare(["codex"], dry_run=True)))

    def test_a_studio_lock_inside_the_folder_agents_work_in_gets_a_note(self):
        work = os.path.join(self.root, "project")
        os.makedirs(work)
        with mock.patch.object(sl, "_real_script", lambda: os.path.join(work, "studio_lock.py")), \
                mock.patch.object(sl.os, "getcwd", lambda: work), \
                mock.patch.object(sl, "setup_script_place", sl._real_script_place):
            notes = sl.setup_sandbox_prepare(["claude"], dry_run=True)
        self.assertTrue(any("outside every project" in n for n in notes), notes)


class RoundAReview(PrivateFolder):
    """The review of 8fcac73: mixed builds, planted compiled copies, the private folder's own safety, the service's
    settings, the shared config, the guard's pace, where studio_lock.py lives, and undo's proof."""
    def setUp(self):
        super().setUp()
        p = mock.patch.object(sl, "list_processes", lambda: [])     # this computer's own processes stay out of it
        p.start()
        self.addCleanup(p.stop)

    def test_1_an_older_v4_build_in_the_history_keeps_sandboxes_closed(self):
        sl.log_event("claimed", owner="a")
        self.assertEqual(sl.setup_old_builds(), [])
        before = sl.private_made_time() - sl.datetime.timedelta(hours=1)      # written by it before the switch
        with open(sl.history_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": sl.iso(before), "kind": "claimed", "v": "4.0.0.dev", "owner": "old"}) + "\n")
        self.assertTrue(any("older Studio Lock 4 build" in w for w in sl.setup_old_builds()))

    def test_1_a_running_older_build_keeps_sandboxes_closed(self):
        old = os.path.join(self.home, "old", "studio_lock.py")
        os.makedirs(os.path.dirname(old))
        with open(old, "wb") as f:
            f.write(b"def v4_owner(x):\n    pass\n")
        # 4242 is no real process of ours, so its environment isn't read: on Windows, which ignores a process id's
        # two lowest bits, the runner's own process 4240 could answer for it and name another board.
        uses = mock.patch.object(sl, "process_uses_this_board", lambda pid: True)
        with mock.patch.object(sl, "list_processes", lambda: [(4242, 1, "python3 %s dashboard" % old)]), uses:
            got = sl.setup_old_builds()
        self.assertTrue(any("process 4242" in w for w in got), got)
        with open(old, "ab") as f:
            f.write(sl.SPLIT_MARK.encode())
        with mock.patch.object(sl, "list_processes", lambda: [(4242, 1, "python3 %s dashboard" % old)]), uses:
            self.assertEqual(sl.setup_old_builds(), [])

    def test_2_the_old_compiled_copy_goes_and_a_planted_one_never_loads(self):
        planted = os.path.join(self.home, "pycache", "x", "studio_lock.cpython-3.pyc")
        os.makedirs(os.path.dirname(planted))
        with open(planted, "wb") as f:
            f.write(b"junk")
        self.assertTrue(sl.private_ready())
        self.assertFalse(os.path.exists(os.path.join(self.home, "pycache")))
        with mock.patch.object(sl.sys, "pycache_prefix", os.path.join(self.home, "pycache"), create=True):
            sl.compile_for_boot()
            self.assertFalse(sl._inside(sl.sys.pycache_prefix, self.home))

    @unittest.skipIf(os.name == "nt", "the boot line's planted-copy check off Windows")
    def test_2_the_boot_line_never_takes_an_inherited_cache_prefix(self):
        d = os.path.join(self.home, "code")
        os.makedirs(d)
        p = os.path.join(d, "probe_pfx.py")
        with open(p, "w") as f:
            f.write("import sys\nprint(sys.pycache_prefix)\n")
        env = dict(os.environ, STUDIO_LOCK_HOME=self.home, PYTHONPYCACHEPREFIX=os.path.join(self.home, "pycache"))
        r = subprocess.run(sl.self_command([], script=p), capture_output=True, text=True, env=env, cwd=d)
        self.assertNotIn(os.path.join(self.home, "pycache"), r.stdout)

    @unittest.skipIf(os.name == "nt", "POSIX owner and mode")
    def test_3_a_linked_or_open_private_folder_is_refused(self):
        os.makedirs(os.path.join(self.home, "x"))
        os.symlink(os.path.join(self.home, "x"), self.private)
        with self.assertRaises(sl.PrivateUnsafe):
            sl.person_path("person.key")
        os.unlink(self.private)
        os.makedirs(self.private)
        os.chmod(self.private, 0o777)
        sl._PRIVATE_SAFE.clear()
        with self.assertRaises(sl.PrivateUnsafe):
            sl.lockdown()
        err = io.StringIO()
        with mock.patch.object(sl, "main", lambda argv=None: sl.lockdown()), mock.patch("sys.stderr", err):
            self.assertEqual(sl.main_quiet_pipe(), 1)
        self.assertIn("isn't safe", err.getvalue())

    def test_3_the_private_folder_is_made_for_this_user_alone(self):
        ok = sl.private_ready()
        self.assertTrue(ok, [r.get("why") for r in sl.read_history() if r.get("kind") == "private_folder_failed"])
        self.assertIsNone(sl.private_problem())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(self.private).st_mode), 0o700)

    def test_3_a_board_on_a_drive_root_keeps_its_private_folder_in_the_profile(self):
        root = os.path.splitdrive(os.getcwd())[0] + os.sep
        board = os.path.join(root, "B7Dev", "studio_board.json")
        real = os.path.splitdrive
        drive = real if os.name == "nt" else (lambda p: ("C:", p))      # stands in for a drive off Windows
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_known_folder", lambda g: "/la"), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_BOARD": board}), \
                mock.patch.object(sl.os.path, "splitdrive", drive):
            got = sl.private_dir()
        self.assertTrue(got.startswith(os.path.join("/la", "Studio Lock", "private", "B7Dev-")), got)
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_known_folder", lambda g: "/la"):
            self.assertEqual(sl.private_dir(), self.private)              # deeper folders: the sibling, as before

    def test_4_the_service_takes_settings_only_from_the_private_folder(self):
        self.assertTrue(sl.private_ready())
        shared = os.path.join(self.home, "service-env.json")
        self.assertFalse(sl.service_env_trusted(shared, {}))
        fake = os.path.join(self.home, "work", "b")
        os.makedirs(fake + "-private")
        self.assertFalse(sl.service_env_trusted(os.path.join(fake + "-private", "service-env.json"),
                                                {"STUDIO_LOCK_BOARD": os.path.join(fake, "board.json")}))
        self.assertTrue(sl.service_env_trusted(sl.service_env_file(), {}))

    def test_4_migration_moves_the_service_settings(self):
        sl.write_json(os.path.join(self.home, "service-env.json"), {"env": {}})
        self.assertTrue(sl.private_ready())
        self.assertFalse(os.path.exists(os.path.join(self.home, "service-env.json")))
        self.assertTrue(os.path.exists(os.path.join(self.private, "service-env.json")))

    def test_5_the_shared_config_only_tightens(self):
        os.environ.pop("STUDIO_LOCK_CORES", None)
        cfg_p = os.path.join(self.home, "config.json")
        sl.write_json(cfg_p, {"machine": {"cores": 16, "memory_gb": 64, "keep_cores": 4, "keep_memory_gb": 16},
                              "legacy_pc_sheet": os.path.join(self.home, "pc.json")})
        self.assertTrue(sl.private_ready())                               # the person's copy, made by the move
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_CORES": "", "STUDIO_LOCK_MEMORY_GB": ""}):
            before = sl.machine(sl.load_config(cfg_p), v4=True)
            sl.write_json(cfg_p, {"machine": {"cores": 64, "memory_gb": 256, "keep_cores": 0, "keep_memory_gb": 0}})
            after = sl.machine(sl.load_config(cfg_p), v4=True)
            self.assertEqual((after["keep_cores"], after["budget_cores"], after["budget_memory_gb"]),
                             (before["keep_cores"], before["budget_cores"], before["budget_memory_gb"]))
            self.assertTrue(sl.load_config(cfg_p).get("legacy_pc_sheet"))
            sl.write_json(cfg_p, {"machine": {"keep_cores": 8}})          # asking to keep more counts
            self.assertEqual(sl.machine(sl.load_config(cfg_p))["keep_cores"], 8)
            # (Studio Lock 4 keeps no cores aside for anyone, never-slower e7ed660: there a shared config can't widen
            # the budget either)
            self.assertLessEqual(sl.machine(sl.load_config(cfg_p), v4=True)["budget_cores"], before["budget_cores"])

    def test_5_a_shared_catalog_is_never_read(self):
        self.assertTrue(sl.private_ready())
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [{"name": "planted-tool"}]})
        sl._TOOLS.clear()
        self.assertNotIn("planted-tool", [t["name"] for t in sl.tools()])

    def test_6_a_fresh_shared_time_or_a_held_lock_never_stops_the_services_guard(self):
        sl.write_json(sl.person_path("guard.json"), {"t": time.time() + 0.0, "level": "normal"})
        ran = []
        with mock.patch.object(sl, "_guard_tick", lambda force, startup, cfg, own=False: ran.append(force) or ({}, [])), \
                mock.patch.object(sl, "mark_paused", lambda m: None):
            with sl.BoardLock(sl.person_path("guard.lock"), wait=1):
                sl._GUARD_OWN.clear()
                sl.guard_tick(service=True)
        self.assertEqual(ran, [True])

    def test_7_studio_lock_in_a_git_work_tree_is_refused(self):
        repo = os.path.join(self.home, "proj")
        os.makedirs(os.path.join(repo, ".git"))
        with mock.patch.object(sl, "_real_script", lambda: os.path.join(repo, "studio_lock.py")):
            self.assertIn("git work tree", sl.setup_script_place() or "")

    def test_12_a_changed_old_copy_stays_and_board_allow_flags_move(self):
        sl.write_json(sl.board_path(), {"version": 3, "holds": [{"id": "h9", "guard_allow": True, "owner": "a"}],
                                        "queue": [], "down": {}})
        sl.write_json(os.path.join(self.home, "lockdown.json"), {"since": sl.iso()})
        real = sl._read_plain
        calls = []

        def changing(p, limit=None):
            got = real(p, limit)
            if p.endswith("lockdown.json") and sl._inside(p, self.home) and calls.count(p):
                return b"changed"
            calls.append(p)
            return got
        with mock.patch.object(sl, "_read_plain", changing):
            self.assertTrue(sl.private_ready())
        self.assertTrue(os.path.exists(os.path.join(self.home, "lockdown.json")))   # changed meanwhile: stays
        self.assertEqual(sl.guard_allowed(), {"h9"})
        self.assertNotIn("guard_allow", sl.load_board()["holds"][0])

    @unittest.skipIf(os.name == "nt", "links")
    def test_12_the_audit_fallback_never_follows_a_link(self):
        sl.private_ready()
        target = os.path.join(self.home, "elsewhere.txt")
        os.symlink(target, os.path.join(self.home, "audit.jsonl"))
        real = os.open

        def no_private(p, *a, **k):
            if sl._inside(p, self.private):
                raise PermissionError(13, "Permission denied", p)
            return real(p, *a, **k)
        with mock.patch.object(sl.os, "open", no_private):
            sl.audit("test", "x")
        self.assertFalse(os.path.exists(target))


class RoundAReviewSetup(SandboxSetupBase):
    def test_9_a_folder_the_person_listed_stays_after_undo(self):
        toml = "sandbox_mode = \"workspace-write\"\n[sandbox_workspace_write]\nwritable_roots = [\"/opt/x\", %s]\n" % \
            sl.toml_str(self.sl_home)
        self.write(self.h(".codex", "config.toml"), toml)
        self.run_setup(tools=["codex"], yes=True, service=False)
        self.assertEqual(self.read(self.h(".codex", "config.toml")), toml)
        self.run_setup(undo=True, yes=True, service=False)
        self.assertEqual(self.read(self.h(".codex", "config.toml")), toml)

    def test_9_a_planted_hint_never_removes_the_persons_folder(self):
        toml = "[sandbox_workspace_write]\nwritable_roots = ['/opt/x', '/home/me/needed']\n"
        self.write(self.h(".codex", "config.toml"), toml)
        self.run_setup(tools=["codex"], yes=True, service=False)
        m = sl.setup_manifest()
        for rec in m["files"].values():
            if rec.get("format") == "codex-toml":
                rec["created_keys"] = ["codex-root:/home/me/needed"] + rec["created_keys"]
        sl.setup_save_manifest(m)
        self.run_setup(undo=True, yes=True, service=False)
        self.assertEqual(self.read(self.h(".codex", "config.toml")), toml)

    def test_10_a_spaced_empty_list_comes_back(self):
        toml = "[ sandbox_workspace_write ]\t# t\nwritable_roots\t=\t[ ]\n"
        self.write(self.h(".codex", "config.toml"), toml)
        self.run_setup(tools=["codex"], yes=True, service=False)
        self.assertIn(self.sl_home, self.read(self.h(".codex", "config.toml")))
        self.run_setup(undo=True, yes=True, service=False)
        self.assertEqual(self.read(self.h(".codex", "config.toml")), toml)

    def test_11_the_closing_words_name_only_what_changed(self):
        self.write(self.h(".codex", "config.toml"), "sandbox_mode = \"read-only\"\n")
        code, out = self.run_setup(tools=["codex"], yes=True, service=False)
        self.assertNotIn("may now write", out)
        self.assertIn("No sandbox setting was changed", out)

    def test_13_codex_profiles_that_dont_exist_and_modes_that_need_nothing(self):
        for text, words in (("default_permissions = \"nosuch\"\n", "isn't defined"),
                            ("sandbox_mode = \"read-only\"\n", "read-only"),
                            ("sandbox_mode = \"danger-full-access\"\n", "writable already")):
            new, changes, hints, note = sl.codex_toml_add(text, [self.sl_home])
            self.assertEqual((new, changes), (text, []))
            self.assertIn(words, note)

    def test_8_claude_codes_file_tools_are_kept_out_of_the_private_folder(self):
        self.write(self.h(".claude", "settings.json"), "{}\n")
        self.run_setup(tools=["claude"], yes=True, service=False)
        s = json.loads(self.read(self.h(".claude", "settings.json")))
        self.assertIn(sl.claude_deny_rule(sl.private_dir()), s["permissions"]["deny"])
        self.assertTrue(sl.claude_deny_rule(sl.private_dir()).startswith("Edit(//"))
        self.run_setup(undo=True, yes=True, service=False)
        self.assertFalse(os.path.exists(self.h(".claude", "settings.json")) and
                         "deny" in self.read(self.h(".claude", "settings.json")))


class SecondReview(Base):
    """The review of 2280104: writes through links in the shared folder, limits the shared config could loosen, the
    guard's own state, which old history rows count, nothing written beside studio_lock.py, Windows access entries."""
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": self.home})
        p.start()
        self.addCleanup(p.stop)
        for k in ("STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY", "STUDIO_LOCK_OWNER_FILE"):
            os.environ.pop(k, None)
        self.private = self.home + "-private"
        p = mock.patch.object(sl, "list_processes", lambda: [])
        p.start()
        self.addCleanup(p.stop)

    @unittest.skipIf(os.name == "nt", "links")
    def test_1_a_linked_history_or_ticket_log_is_never_written_through(self):
        self.assertTrue(sl.private_ready())
        target = os.path.join(self.home, "bashrc")
        with open(target, "w") as f:
            f.write("mine\n")
        os.symlink(target, sl.history_path())
        sl.log_event("claimed", owner="a", job="x$(touch PWNED)")
        with open(target) as f:
            self.assertEqual(f.read(), "mine\n")
        os.unlink(sl.history_path())
        os.link(target, sl.history_path())                      # a second name for the same file
        sl.log_event("claimed", owner="a")
        with open(target) as f:
            self.assertEqual(f.read(), "mine\n")
        os.unlink(sl.history_path())
        outside = os.path.join(self.home, "..", "outside-tickets")
        os.makedirs(outside)
        self.addCleanup(shutil.rmtree, outside, True)
        shutil.rmtree(sl.path("tickets"), True)
        os.symlink(outside, sl.path("tickets"))
        with self.assertRaises(OSError):
            sl.ticket_file("t1a2b3c4d", "log")
        for stamp in (os.path.join(self.home, "stamp"),):
            os.symlink(target, stamp)
            sl.write_bytes_safe(stamp, b"x")                    # a stamp replaces the link, never its target
            self.assertFalse(os.path.islink(stamp))
        with open(target) as f:
            self.assertEqual(f.read(), "mine\n")

    def test_1_every_write_mode_open_says_how_it_stays_off_links(self):
        import re
        with open(sl.__file__, encoding="utf-8") as f:
            src = f.read().split("\n")
        mode = re.compile(r"""O_WRONLY|O_RDWR|O_CREAT|O_APPEND|["'](?:w|a|x|wb|ab|xb|w\+|r\+|a\+|rb\+)["']""")
        call = re.compile(r"(?<![\w.])open\(|os\.open\(|os\.fdopen\(|io\.open\(")
        ok = ("safe-write", "safe_append_fd(", "append_fd(", "os.devnull", "/dev/tty", "CONOUT$")
        bad = []
        for i, line in enumerate(src):
            m = call.search(line)
            if line.lstrip().startswith("#") or not m:
                continue
            text = line[m.start():] + "\n" + "\n".join(src[i + 1:i + 3])
            if mode.search(text[:300]) and not any(k in "\n".join(src[i:i + 3]) for k in ok):
                bad.append("%d: %s" % (i + 1, line.strip()))
        self.assertEqual(bad, [])

    def test_2_every_limit_in_the_shared_config_only_tightens(self):
        cfg_p = os.path.join(self.home, "config.json")
        sl.write_json(cfg_p, {"resources": {"comfyui": {"gpu": True, "processes": ["comfy"]}}})
        self.assertTrue(sl.private_ready())
        sl.write_json(sl.private_config_path(), {
            "encoders": 2, "disk_floor_gb": 20, "stuck_minutes": 30, "leftover_idle_minutes": 60,
            "ticket_wait_seconds": 100, "resources": {"comfyui": {"gpu": True, "processes": ["comfy"]}}})
        sl.write_json(cfg_p, {"encoders": 9, "disk_floor_gb": 1, "stuck_minutes": 5, "leftover_idle_minutes": 9999,
                              "ticket_wait_seconds": 99999, "width": False,
                              "resources": {"comfyui": {"gpu": False, "processes": []}}})
        c = sl.load_config(cfg_p)
        self.assertEqual((c["encoders"], c["disk_floor_gb"], c["stuck_minutes"], c["leftover_idle_minutes"],
                          c["ticket_wait_seconds"]), (2, 20, 30, 60, 100))
        self.assertIsNot(c.get("width"), False)
        self.assertTrue(c["resources"]["comfyui"]["gpu"])
        self.assertIn("comfy", c["resources"]["comfyui"]["processes"])
        sl.write_json(cfg_p, {"encoders": 1, "disk_floor_gb": 50, "stuck_minutes": 90, "leftover_idle_minutes": 5,
                              "ticket_wait_seconds": 10, "resources": {"comfyui": {}}})
        c = sl.load_config(cfg_p)                               # asking for more care counts
        self.assertEqual((c["encoders"], c["disk_floor_gb"], c["stuck_minutes"], c["leftover_idle_minutes"],
                          c["ticket_wait_seconds"]), (1, 50, 90, 5, 10))
        os.remove(sl.private_config_path())                     # no value of the person's: the defaults hold
        sl.write_json(cfg_p, {"encoders": 99, "disk_floor_gb": 0, "stuck_minutes": 0, "leftover_idle_minutes": 1e9,
                              "ticket_wait_seconds": 1e9})
        c = sl.load_config(cfg_p)
        self.assertEqual((c["stuck_minutes"], c["leftover_idle_minutes"], c["ticket_wait_seconds"]),
                         (sl.STUCK_MINUTES, sl.LEFTOVER_IDLE_MINUTES, sl.TICKET_WAIT_SECONDS))
        self.assertLessEqual(sl.encoder_cap(None, c.get("_shared_encoders", c.get("encoders"))),
                             sl.encoder_cap(None, None) or 99)

    def test_4_the_services_guard_keeps_its_own_state(self):
        sl.write_json(sl.person_path("guard.json"), {"t": time.time() - 3, "bucket": 0.0, "level": "normal"})
        sl._GUARD_OWN.clear()
        self.addCleanup(sl._GUARD_OWN.clear)
        sl._GUARD_OWN["st"] = {"t": time.time() - 3, "bucket": 9.0, "level": "critical"}
        with mock.patch.object(sl, "guard_memory", lambda: None), \
                mock.patch.object(sl, "pressure_level", lambda m, st, t: ("normal", None)):
            st, _ = sl._guard_tick(True, False, None, own=True)
        self.assertGreater(st["bucket"], 5.0)                   # from its memory (9 less the time), not the file (0)

    def test_5_only_rows_from_before_the_private_folder_count_and_say_until_when(self):
        self.assertTrue(sl.private_ready())
        made = sl.private_made_time()
        with open(sl.history_path(), "a", encoding="utf-8") as f:   # an agent's row after the switch: no
            f.write(json.dumps({"time": sl.iso(made + sl.datetime.timedelta(seconds=5)), "kind": "claimed",
                                "v": "4.0.0.dev", "owner": "old"}) + "\n")
        self.assertEqual(sl.setup_old_builds(), [])
        with open(sl.history_path(), "a", encoding="utf-8") as f:   # the old build's own row, before it
            f.write(json.dumps({"time": sl.iso(made - sl.datetime.timedelta(hours=2)), "kind": "claimed",
                                "v": "4.0.0.dev", "owner": "old"}) + "\n")
        got = " ".join(sl.setup_old_builds())
        self.assertIn("Wait until", got)

    def test_6_a_hook_writes_nothing_beside_studio_lock(self):
        d = os.path.join(self.home, "tool")
        os.makedirs(d)
        shutil.copy(sl.__file__, os.path.join(d, "studio_lock.py"))
        env = dict(os.environ, STUDIO_LOCK_HOME=self.home)
        subprocess.run([sys.executable, "-I", "-c", sl.SETUP_HOOK_CODE, os.path.join(d, "studio_lock.py"),
                        "nosuchhook"], env=env, capture_output=True, timeout=120, input=b"{}")
        self.assertEqual(sorted(os.listdir(d)), ["studio_lock.py"])

    def test_7_windows_access_entries_of_every_allow_kind_are_read(self):
        sid = b"\x01\x01" + b"\x00" * 10
        w = (0x2).to_bytes(4, "little")
        self.assertEqual(sl.win_ace_sid_offset(bytes([0, 0]) + b"\x00\x00" + w + sid), 8)
        self.assertEqual(sl.win_ace_sid_offset(bytes([9, 0]) + b"\x00\x00" + w + sid), 8)
        for flags, off in ((0, 12), (1, 28), (2, 28), (3, 44)):
            for kind in (5, 11):
                raw = bytes([kind, 0]) + b"\x00\x00" + w + flags.to_bytes(4, "little") + b"\x00" * 32 + sid
                self.assertEqual(sl.win_ace_sid_offset(raw), off, (kind, flags))
        self.assertIsNone(sl.win_ace_sid_offset(bytes([1, 0]) + b"\x00\x00" + w + sid))     # a deny entry
        self.assertIsNone(sl.win_ace_sid_offset(bytes([0, 0x8]) + b"\x00\x00" + w + sid))   # inherit only
        self.assertIsNone(sl.win_ace_sid_offset(bytes([0, 0]) + b"\x00\x00" + (0x1).to_bytes(4, "little") + sid))

    def test_7_no_local_appdata_means_no_private_folder_on_the_drive(self):
        root = os.path.splitdrive(os.getcwd())[0] + os.sep
        board = os.path.join(root, "B7Dev", "studio_board.json")
        drive = os.path.splitdrive if os.name == "nt" else (lambda p: ("C:", p))
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_known_folder", lambda g: None), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_BOARD": board}), \
                mock.patch.object(sl.os.path, "splitdrive", drive):
            with self.assertRaises(sl.PrivateUnsafe):
                sl.private_dir()


class SecondReviewSetup(SandboxSetupBase):
    def test_3_a_private_folder_where_agents_work_is_refused(self):
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.root)                                     # the private folder sits inside the current folder
        code, out = self.run_setup(tools=["codex"], yes=True, service=False)
        self.assertIn("no folder was added to the agents' sandboxes", out)
        self.assertFalse(os.path.exists(self.h(".codex", "config.toml")) and
                         self.sl_home in self.read(self.h(".codex", "config.toml")))

    def test_3_claude_code_may_not_write_studio_lock_or_its_python_or_read_the_key(self):
        self.write(self.h(".claude", "settings.json"), "{}\n")
        code, out = self.run_setup(tools=["claude"], yes=True, service=False)
        self.assertEqual(code, 0, out)
        s = json.loads(self.read(self.h(".claude", "settings.json")))
        for d in (sl.private_dir(), os.path.dirname(sl._real_script()), os.path.dirname(sl._real_exe())):
            self.assertIn(sl.claude_deny_rule(d), s["permissions"]["deny"])
            if os.name != "nt":                                 # native Windows: no sandbox, the deny rules only
                self.assertIn(d, s["sandbox"]["filesystem"]["denyWrite"])
        if os.name != "nt":
            self.assertEqual(s["sandbox"]["filesystem"]["denyRead"], [os.path.join(sl.private_dir(), "person.key")])
        else:
            self.assertNotIn("sandbox", s)
        self.assertNotIn("which no sandbox may write", out)
        self.run_setup(undo=True, yes=True, service=False)
        self.assertEqual(self.read(self.h(".claude", "settings.json")), "{}\n")

    def test_9_a_hint_planted_in_the_shared_folder_never_removes_the_persons_rule(self):
        rule = sl.claude_deny_rule(sl.private_dir())
        mine = json.dumps({"permissions": {"deny": [rule]}}, indent=2) + "\n"
        self.write(self.h(".claude", "settings.json"), mine)
        self.run_setup(tools=["claude"], yes=True, service=False)
        planted = os.path.join(sl.path("setup"), "manifest.json")
        m = sl.setup_manifest()
        for rec in m["files"].values():
            rec["created_keys"] = list(rec.get("created_keys") or []) + ["json:permissions.deny:" + rule]
        os.makedirs(os.path.dirname(planted), exist_ok=True)
        with open(planted, "w", encoding="utf-8") as f:
            json.dump(m, f)
        self.run_setup(undo=True, yes=True, service=False)
        self.assertIn(rule, json.loads(self.read(self.h(".claude", "settings.json")))["permissions"]["deny"])


if __name__ == "__main__":
    unittest.main()
