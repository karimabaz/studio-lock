"""Studio Lock 4: tool caches a sandbox can't write, the review of ba3d790 (one class per finding). Each test failed
on ba3d790. Run: python -m unittest discover tests"""
import datetime
import json
import os
import shutil
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402

CFG = {"resources": {}}
REAL_ENV = dict(os.environ)                                             # this computer's own, before any test
STRIP = ("CODEX_", "XDG_", "PIP_", "npm_config", "NPM_CONFIG", "pnpm_config", "PNPM_", "HF_", "HUGGINGFACE", "GO",
         "YARN_", "BUN_", "UV_", "POETRY_", "NUGET_", "PLAYWRIGHT_", "electron_config", "VIRTUAL_ENV",
         "STUDIO_LOCK_CACHE_REDIRECT")


class Case(Base):
    """A person's home folder of its own (so no real config or cache is read), the catalog read again, a project."""
    def setUp(self):
        super().setUp()
        self.in_home()
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in list(os.environ):
            if k.startswith(STRIP) or k.upper().startswith(tuple(x.upper() for x in STRIP)):
                os.environ.pop(k)
        self.h = os.path.realpath(os.path.join(self.home, "person"))
        os.makedirs(self.h)
        os.environ.update(HOME=self.h, USERPROFILE=self.h, LOCALAPPDATA=os.path.join(self.h, "AppData", "Local"),
                          APPDATA=os.path.join(self.h, "AppData", "Roaming"))
        sl._TOOLS.clear()
        sl._PROBED.clear()
        self.addCleanup(sl._TOOLS.clear)
        self.addCleanup(sl._PROBED.clear)
        self.w = os.path.realpath(os.path.join(self.home, "proj"))
        os.makedirs(self.w)
        self.other_user_mock = mock.patch.object(sl, "_other_user", return_value=False)
        self.other_user_mock.start()
        self.addCleanup(self.stop_other_user_mock)

    def stop_other_user_mock(self):
        try:
            self.other_user_mock.stop()
        except RuntimeError:                                            # stopped already (WindowsUsers)
            pass

    def blocked(self, *frags):
        """A _writable where folders containing one of these parts can't be written."""
        return mock.patch.object(sl, "_writable", side_effect=lambda f: not any(
            x in f.replace("\\", "/") for x in frags))

    def sandbox(self):
        return mock.patch.dict(os.environ, {"CODEX_SANDBOX": "seatbelt"})

    def plan(self, cmd, owner="codex", on=True):
        sl._PROBED.clear()
        return sl.cache_plan(cmd, owner, on, cwd=self.w)

    def write(self, rel, text):
        p = os.path.join(self.w, rel) if not os.path.isabs(rel) else rel
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def store(self):
        return os.path.join(self.w, ".studio-lock", "cache", "pnpm", "store")


def pnpm_denied(home):
    return ("ERR_PNPM_EACCES  EACCES: permission denied, mkdir '%s/.local/share/pnpm/store/v10'\n" % home).encode()


class OneStorePerProject(Case):
    """Finding 1: a moved pnpm store sticks to the project for every later job and owner."""
    def test_a_moved_store_is_used_by_every_later_job_and_owner(self):
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        with self.sandbox(), self.blocked("/pnpm/store", "/pnpm-cache", "/.cache/pnpm"):
            got = self.plan(["pnpm", "install"])
        self.assertEqual(got["vars"]["npm_config_store_dir"], self.store())
        got = self.plan(["pnpm", "run", "build"], owner="antigravity")    # no sandbox, nothing probed: kept
        self.assertEqual(got["vars"].get("npm_config_store_dir"), self.store())

    def test_the_store_node_modules_was_built_from_is_kept(self):
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        self.write("node_modules/.modules.yaml", "layoutVersion: 5\nstoreDir: %s/v10\n" % self.store())
        got = self.plan(["pnpm", "install"], owner="someone")
        self.assertEqual(got["vars"].get("npm_config_store_dir"), self.store())

    def test_only_the_cache_dir_moves_when_only_it_is_blocked(self):
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        with self.sandbox(), self.blocked("/.cache/pnpm", "/pnpm-cache", "/Caches/pnpm"):
            got = self.plan(["pnpm", "install"])
        self.assertIn("npm_config_cache_dir", got["vars"])
        self.assertNotIn("npm_config_store_dir", got["vars"])

    def test_the_agent_is_told_how_to_make_every_terminal_agree(self):
        with self.blocked("/pnpm/store"):
            hit = sl.explain_failure(1, pnpm_denied(self.h), [], [], CFG, owner="codex", cwd=self.w)
        self.assertIn("storeDir: .studio-lock/cache/pnpm/store", hit["next"])
        self.assertIn("pnpm-workspace.yaml", hit["next"])
        self.assertIn("never edits project files", hit["next"])

    def test_a_store_switch_error_is_this_cause_with_its_fix(self):
        self.write("node_modules/.modules.yaml", "storeDir: %s/v10\n" % self.store())
        for text in (b" ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY  Aborted removal of modules directory due to no "
                     b"TTY\n", b" ERR_PNPM_UNEXPECTED_STORE  Unexpected store location\n"):
            hit = sl.explain_failure(1, text, [], [], CFG, owner="codex", cwd=self.w)
            self.assertEqual((hit["why_code"], hit["tool"]), ("sandbox_cache", "pnpm"), text)
            self.assertIn("storeDir: .studio-lock/cache/pnpm/store", hit["next"])
            self.assertIn("confirm-modules-purge=false", hit["next"])


class HintOnlyForInstalls(Case):
    """Finding 2: the missing-module hint names the install only for what the install should have put there."""
    def setUp(self):
        super().setUp()
        with self.blocked("/pnpm/store"):
            hit = sl.explain_failure(1, pnpm_denied(self.h), [], [], CFG, owner="codex", cwd=self.w)
        sl.note_sandbox("codex", 1, hit, {"cache_words": ["pnpm", "install"]}, cwd=self.w)
        self.write("package.json", '{"devDependencies": {"typescript": "5.7.2", "vite": "6.0.0"}}')

    def hint(self, text, owner="codex"):
        h = sl.explain_failure(1, text, [], [], CFG, owner=owner, cwd=self.w)
        return h and h["why_code"]

    def test_ordinary_errors_are_not_blamed_on_the_install(self):
        for text in (b"Error [ERR_MODULE_NOT_FOUND]: Cannot find module '/proj/src/utlis.js' imported from "
                     b"/proj/src/index.js\n", b"sh: 1: docker: command not found\n",
                     b'ERR_PNPM_NO_SCRIPT  Missing script: buidl\nCommand "buidl" not found.\n'):
            self.assertIsNone(self.hint(text), text)

    def test_what_the_install_provides_is(self):
        for text in (b"sh: 1: tsc: not found\n", b"'vite' is not recognized as an internal or external command,\n",
                     b"Error [ERR_MODULE_NOT_FOUND]: Cannot find package 'vite' imported from /proj/x.js\n",
                     b"Error: Cannot find module '/proj/node_modules/typescript/bin/tsc'\n"):
            self.assertEqual(self.hint(text), "sandbox_cache_after", text)

    def test_any_later_good_install_there_clears_it(self):
        sl.note_sandbox("antigravity", 0, None, {"cache_words": ["pnpm", "install"]}, cwd=self.w)
        self.assertIsNone(self.hint(b"sh: 1: tsc: not found\n"))


class OthersSettingsWin(Case):
    """Finding 3: anything that already moves a cache wins, and the folder probed is the one the tool would use."""
    def test_settings_that_move_caches_already(self):
        env = {"CODEX_SANDBOX": "seatbelt", "XDG_CACHE_HOME": self.w + "/.xdg", "HF_HOME": self.w + "/.hf",
               "GOPATH": self.w + "/.gopath", "XDG_DATA_HOME": self.w + "/.xdgdata"}
        with mock.patch.dict(os.environ, env), self.blocked(""):
            for cmd in (["pip", "install", "x"], ["hf", "download", "m"], ["go", "build"], ["pnpm", "install"]):
                self.assertEqual(self.plan(cmd)["vars"], {}, cmd)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the XDG defaults are pnpm's and pip's folders on Linux")
    def test_a_variable_set_to_its_default_moves_nothing(self):
        """Found by the openSUSE CI job: its login shell sets XDG_DATA_HOME to the default."""
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        env = {"CODEX_SANDBOX": "seatbelt", "XDG_DATA_HOME": os.path.join(self.h, ".local", "share") + os.sep,
               "XDG_CACHE_HOME": os.path.join(self.h, ".cache")}
        with mock.patch.dict(os.environ, env), self.blocked(""):
            self.assertIn("npm_config_store_dir", self.plan(["pnpm", "install"])["vars"])
            self.assertIn("PIP_CACHE_DIR", self.plan(["pip", "install", "x"])["vars"])

    def test_the_persons_own_config_wins_and_a_comment_does_not_count(self):
        self.write(os.path.join(self.h, ".npmrc"), "store-dir=/data/pnpm-store\n")
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        with self.sandbox(), self.blocked(""):
            got = self.plan(["pnpm", "i"])
        self.assertNotIn("npm_config_store_dir", got["vars"])
        self.assertIn("npm_config_cache_dir", got["vars"])
        os.remove(os.path.join(self.h, ".npmrc"))
        self.write("pnpm-workspace.yaml", "# storeDir: was here once\npackages: []\n")
        with self.sandbox(), self.blocked(""):
            self.assertIn("npm_config_store_dir", self.plan(["pnpm", "i"])["vars"])

    def test_pnpm_store_on_another_drive(self):
        """There the store is at the drive's root, outside the home folder: explained, never probed."""
        self.assertEqual(sl._root_store("D:\\work\\app", "C:\\Users\\k", True), "D:\\.pnpm-store")
        self.assertFalse(sl._probe_ok("/.pnpm-store"))
        self.assertIsNone(sl._root_store("C:\\work\\app", "C:\\Users\\k", True))
        self.assertIsNone(sl._root_store(self.w, self.h, False))         # the same file system here


class NoPromiseWithoutProof(Case):
    """Finding 4: the move is promised only when a check right then confirms the block."""
    def npm_text(self):
        return ("npm ERR! code EACCES\nnpm ERR! path %s/.npm/_cacache/tmp/9f\nnpm ERR! errno -13\nnpm ERR! Your cache "
                "folder contains root-owned files, due to a bug in\n" % self.h).encode()

    def test_root_owned_npm_cache_gets_the_manual_fix(self):
        with self.blocked("/nothing/"):
            hit = sl.explain_failure(1, self.npm_text(), [], [], CFG, owner="me", cwd=self.w)
        self.assertIn("a sandbox or file permissions", hit["why"])
        self.assertNotIn("Studio Lock now points", hit["next"])
        self.assertIn("owned by another account", hit["next"])
        sl.note_sandbox("me", 1, hit, {"cache_words": ["npm", "ci"]}, cwd=self.w)
        with self.blocked("/nothing/"):
            self.assertEqual(self.plan(["npm", "ci"], owner="me")["vars"], {})

    def test_a_confirmed_block_is_promised(self):
        with self.blocked("/.npm", "/npm-cache"):                      # the folder npm uses on this system
            hit = sl.explain_failure(1, self.npm_text(), [], [], CFG, owner="me", cwd=self.w)
        self.assertIn("Studio Lock now points npm's cache inside the project", hit["next"])

    def test_the_place_is_said_once(self):
        with self.blocked(""):
            hit = sl.explain_failure(1, b"npm ERR! code EACCES\nnpm ERR! path /opt/x/.npm/_cacache/tmp/9f\n",
                                     [], [], CFG, cwd=self.w)
        self.assertEqual(hit["why"].count("outside the working folder"), 1, hit["why"])


class PathsWithSpaces(Case):
    """Found by the Unicode CI job: a quoted path with spaces on macOS or Linux is read whole."""
    def test_quoted_posix_paths_with_spaces(self):
        w = os.path.join(self.home, "My Projects", "app 2")
        os.makedirs(w)
        store = os.path.join(w, ".studio-lock", "cache", "pnpm", "store", "v10", "files", "aa")
        text = ('ERR_PNPM_LINKING_FAILED failed to import "%s" to "%s": EACCES: permission denied\n' % (
            store, os.path.join(w, "node_modules", ".pnpm", "x"))).encode()
        hit = sl.explain_failure(1, text, [], [], CFG, owner="codex", cwd=w, redirect=["pnpm"])
        self.assertEqual((hit["tool"], hit["copy"]), ("pnpm", True))
        text = b"EACCES: permission denied, mkdir '/Users/Karim Baz/Library/Caches/pip/http-v2/a'\n"
        with self.blocked(""):
            hit = sl.explain_failure(1, text, [], [], CFG, owner="codex", cwd=self.w)
        self.assertEqual((hit["tool"], hit["evidence"].split(" in ")[-1]), ("pip", "~/Library/Caches"))
        self.assertNotIn("Karim", json.dumps(hit))


class RightNamesForTheRightJobs(Case):
    """Findings 5 and 6: names by version, and only for jobs that use the tool."""
    def test_pnpm_names_follow_its_version(self):
        for pm, want, other in (("pnpm@10.28.0", "npm_config_store_dir", "pnpm_config_store_dir"),
                                ("pnpm@11.2.0", "pnpm_config_store_dir", "npm_config_store_dir")):
            self.write("package.json", '{"packageManager": "%s"}' % pm)
            shutil.rmtree(os.path.join(self.w, ".studio-lock"), True)
            with self.sandbox(), self.blocked(""):
                got = self.plan(["pnpm", "install"])
            self.assertIn(want, got["vars"])
            self.assertNotIn(other, got["vars"])

    def test_only_jobs_that_use_the_tool(self):
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        with self.sandbox(), self.blocked(""):
            self.assertIn("npm_config_store_dir", self.plan(["pnpm", "install"])["vars"])
            for cmd in (["npm", "run", "build"], ["python", "-m", "pytest"]):
                self.assertEqual([k for k in self.plan(cmd)["vars"] if "store" in k or "pnpm" in k], [], cmd)
            self.assertIn("npm_config_store_dir", self.plan(["bash", "-lc", "cd web && pnpm i"])["vars"])

    def test_yarn_names_follow_its_version(self):
        self.write(".yarnrc.yml", "nodeLinker: node-modules\n")
        with self.sandbox(), self.blocked(""):
            self.assertEqual(sorted(self.plan(["yarn", "install"])["vars"]), ["YARN_GLOBAL_FOLDER"])
        os.remove(os.path.join(self.w, ".yarnrc.yml"))
        shutil.rmtree(os.path.join(self.w, ".studio-lock"), True)
        self.write("yarn.lock", "# yarn lockfile v1\n")
        with self.sandbox(), self.blocked(""):
            self.assertEqual(sorted(self.plan(["yarn", "install"])["vars"]), ["YARN_CACHE_FOLDER"])


class WindowsUsers(Case):
    """Finding 7: the Windows "another user" check compares the account, not names."""
    def setUp(self):
        super().setUp()
        self.stop_other_user_mock()                                     # the real _other_user here

    def other(self, sid, profile, home):
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_user_sid", return_value=sid), \
                mock.patch.object(sl, "_win_profile_path", return_value=profile), \
                mock.patch.object(sl.os.path, "expanduser", return_value=home):
            return sl._other_user()

    def test_domain_profiles_and_renamed_accounts_are_the_same_user(self):
        self.assertFalse(self.other("S-1-5-21-1-2-3-1001", "C:\\Users\\karim.B7CORP", "C:\\Users\\karim.B7CORP"))
        self.assertFalse(self.other("S-1-5-21-1-2-3-1001", "C:\\Users\\karim", "C:\\Users\\karim"))
        self.assertTrue(self.other("S-1-5-21-1-2-3-1009", None, "C:\\Users\\karim"))     # no profile of its own
        self.assertTrue(self.other("S-1-5-21-1-2-3-1009", "C:\\Users\\CodexSandboxOffline", "C:\\Users\\karim"))
        self.assertFalse(self.other(None, None, "C:\\Users\\karim"))                         # unknown: no

    @unittest.skipUnless(sl.IS_WIN, "Windows only")
    def test_the_real_account_on_this_computer(self):
        with mock.patch.dict(os.environ, {k: REAL_ENV[k] for k in ("USERPROFILE", "HOME") if k in REAL_ENV}):
            if "HOME" not in REAL_ENV:
                os.environ.pop("HOME", None)
            self.assertFalse(sl._other_user())


class NothingWrittenUnlessMoved(Case):
    """Finding 8: no folder in the project for the off switch or explain-only tools; old blocks expire."""
    def test_off_switch_and_explain_only_write_nothing_there(self):
        cg = ("error: failed to open: %s/.cargo/registry/.package-cache\n\nCaused by:\n  Permission denied (os "
              "error 13)\n" % self.h).encode()
        for text, cfg in ((pnpm_denied(self.h), {"resources": {}, "cache_redirect": False}), (cg, CFG)):
            with self.blocked(""):
                hit = sl.explain_failure(1, text, [], [], cfg, owner="codex", cwd=self.w)
            sl.note_sandbox("codex", 1, hit, {}, cwd=self.w, on=sl.cache_redirect_on(cfg))
            self.assertFalse(os.path.exists(os.path.join(self.w, ".studio-lock")), text)

    def test_a_block_not_seen_for_30_days_expires(self):
        with self.blocked("/pnpm/store"):
            hit = sl.explain_failure(1, pnpm_denied(self.h), [], [], CFG, owner="codex", cwd=self.w)
        sl.note_sandbox("codex", 1, hit, {}, cwd=self.w)
        st = sl._read_json(sl.path(sl.SANDBOX_HOME_STATE), {})
        for f in st["folders"].values():
            for k in f["blocked"]:
                f["blocked"][k] = sl.iso(sl.now() - datetime.timedelta(days=31))
        sl.write_json(sl.path(sl.SANDBOX_HOME_STATE), st)
        with self.blocked(""):
            self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})


class WordsAndCare(Case):
    """Findings 9 and 10: what the cache line says, local times, old probe files, sensitive folders, links."""
    def test_the_cache_line_warns_about_size_and_docker(self):
        self.assertIn(".dockerignore", sl.CACHE_LINE)
        self.assertIn("large", sl.CACHE_LINE)

    def test_the_hint_says_how_long_ago(self):
        with self.blocked("/pnpm/store"):
            hit = sl.explain_failure(1, pnpm_denied(self.h), [], [], CFG, owner="codex", cwd=self.w)
        sl.note_sandbox("codex", 1, hit, {"cache_words": ["pnpm", "install"]}, cwd=self.w)
        self.write("package.json", '{"devDependencies": {"typescript": "5"}}')
        h = sl.explain_failure(1, b"sh: 1: tsc: not found\n", [], [], CFG, owner="codex", cwd=self.w)
        self.assertRegex(h["why"], r"minutes? ago|just now")

    def test_old_probe_files_are_swept(self):
        d = os.path.join(self.h, ".npm")
        os.makedirs(d)
        old, new, other = (os.path.join(d, n) for n in (".studio-lock-probe-%s" % ("a" * 32),
                                                         ".studio-lock-probe-%s" % ("b" * 32), "keep.txt"))
        for p in (old, new, other):
            open(p, "w").close()
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        os.utime(other, (time.time() - 7200, time.time() - 7200))
        self.assertTrue(sl._writable(d))
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new) and os.path.exists(other))

    def test_catalog_folders_refuse_secrets_and_links_out_of_home(self):
        out = os.path.join(self.home, "outside")
        os.makedirs(out)
        caches = ["~/.mytool/cache", "~/.ssh/x", "~/.gnupg", "~/.aws/cli", "~/.config/gh/x"]
        if not sl.IS_WIN:
            os.symlink(out, os.path.join(self.h, "link"))
            caches.append("~/link/cache")
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [{"name": "mytool", "cache_for": ["mytool"],
                      "cache_groups": [{"name": "cache", "vars": ["MYTOOL_CACHE_DIR"], "folders": caches}]}]})
        sl._TOOLS.clear()
        t = {x["name"]: x for x in sl.tools()}["mytool"]
        self.assertEqual(t["cache_groups"][0]["folders"], ["~/.mytool/cache"])


class TicketPruneStamp(Base):
    """Found by two Windows CI jobs: a stamp written a moment ago can read a hair in the future there."""
    def test_a_stamp_just_written_counts_as_now(self):
        self.in_home()
        sl.prune_tickets()
        stamp = sl.path("tickets.pruned")
        ahead = sl.time.time() + 0.5
        os.utime(stamp, (ahead, ahead))
        with mock.patch.object(sl.os, "listdir", side_effect=AssertionError("pruned again within the hour")):
            sl.prune_tickets()
        far = sl.time.time() + 3 * 3600                                 # the clock moved back: prune as before
        os.utime(stamp, (far, far))
        with mock.patch.object(sl.os, "listdir", side_effect=OSError("listed")) as ls:
            sl.prune_tickets()
        self.assertEqual(ls.call_count, 3)              # one pass: out/, then tickets/ for the logs and the rest


# ---------------------------------------------------------------- the final check of 57fa937

def pnpm_home_default(h):
    """Where pnpm's installer points PNPM_HOME on this system (pnpm.io/installation)."""
    if sl.IS_WIN:
        return os.path.join(h, "AppData", "Local", "pnpm")
    return os.path.join(h, "Library", "pnpm") if sys.platform == "darwin" else os.path.join(h, ".local", "share",
                                                                                              "pnpm")


class MoversAtTheirDefault(Case):
    """Check 1: a variable that points where the tool would go anyway is no one's choice."""
    def test_pnpm_home_bun_install_and_gopath_at_their_defaults(self):
        self.write("package.json", '{"packageManager": "pnpm@10.28.0"}')
        for var, val, cmd, key in (("PNPM_HOME", pnpm_home_default(self.h), ["pnpm", "install"], "pnpm/store"),
                                   ("BUN_INSTALL", os.path.join(self.h, ".bun"), ["bun", "install"], "bun/cache"),
                                   ("GOPATH", os.path.join(self.h, "go"), ["go", "build"], "go/mod")):
            with self.sandbox(), mock.patch.dict(os.environ, {var: val}), self.blocked(""):
                self.assertIn(key, self.plan(cmd)["moved"], var)
            with self.sandbox(), mock.patch.dict(os.environ, {var: os.path.join(self.w, "elsewhere")}), \
                    self.blocked(""):
                self.assertNotIn(key, self.plan(cmd)["moved"], var)    # somewhere else: someone's choice


class PnpmHomeEndToEnd(Base):
    """Check 1, end to end: pnpm's installer sets PNPM_HOME, and a blocked store still moves."""
    def test_through_run(self):
        person = os.path.join(self.home, "person")
        os.makedirs(person)
        for k in list(self.env):
            if k.upper().startswith(("XDG_", "PNPM_", "NPM_CONFIG", "CODEX_")):
                self.env.pop(k)
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [
            {"name": "pnpm", "cache_for": ["pnpm", "pnpx", "pnpmjob"]}]})
        with open(os.path.join(self.cwd, "package.json"), "w") as f:
            f.write('{"packageManager": "pnpm@10.28.0"}')
        with open(os.path.join(self.cwd, "pnpmjob.py"), "w") as f:
            f.write("import os, sys\nsys.stdout.buffer.write(('SEEN %s\\n' % os.environ.get('npm_config_store_dir'))"
                    ".encode('utf-8'))\n")
        env = self.v4(HOME=person, USERPROFILE=person, LOCALAPPDATA=os.path.join(person, "AppData", "Local"),
                      APPDATA=os.path.join(person, "AppData", "Roaming"), CODEX_SANDBOX="seatbelt",
                      STUDIO_LOCK_FAKE_CACHE_BLOCKED="pnpm", PNPM_HOME=pnpm_home_default(person))
        code, out = self.cli("run", "--owner", "codex", "--", sys.executable, "-m", "pnpmjob", env=env)
        self.assertEqual(code, 0, out)
        self.assertIn("SEEN " + os.path.join(os.path.realpath(self.cwd), ".studio-lock", "cache", "pnpm", "store"), out)


class ToolWordsAndVersions(Case):
    """Check 2: a tool counts only as the program run, and pnpm's version is asked only when it matters, once."""
    def fake_pnpm(self):
        d = os.path.join(self.home, "bin")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "pnpm.cmd" if sl.IS_WIN else "pnpm")
        with open(p, "w") as f:
            f.write("@echo 10.4.1\n" if sl.IS_WIN else "#!/bin/sh\necho 10.4.1\n")
        os.chmod(p, 0o755)
        return d

    def test_only_the_program_run(self):
        for cmd, want in ((["git", "commit", "-m", "bump pnpm lockfile"], []),
                          (["echo", "pip", "install"], []),
                          (["bash", "-lc", "cd web && pnpm i"], ["pnpm"]),
                          (["sh", "-c", "CI=1 pnpm install --frozen-lockfile"], ["pnpm"]),
                          (["cmd", "/c", "pnpm install"], ["pnpm"]),
                          (["npx", "playwright", "install"], ["npm", "playwright"]),   # npx uses npm's cache
                          (["corepack", "pnpm", "install"], ["pnpm"]),
                          (["python", "-m", "pip", "install", "x"], ["pip"]),
                          (["env", "CI=1", "pnpm", "i"], ["pnpm"]),
                          (["C:\\tools\\pnpm.cmd", "install"], ["pnpm"])):
            self.assertEqual(self.plan(cmd)["matched"], want, cmd)

    def test_the_version_only_after_a_block_and_once(self):
        self.write("package.json", "{}")
        d = self.fake_pnpm()
        with mock.patch.dict(os.environ, {"PATH": d}), mock.patch.object(sl, "_run_version",
                                                                         return_value="10.4.1\n") as rv:
            self.plan(["pnpm", "install"])                                # a normal computer
            self.assertEqual(rv.call_count, 0)
            with self.sandbox(), self.blocked(""):
                got = self.plan(["pnpm", "install"])
            self.assertEqual(rv.call_count, 1)
            self.assertTrue(os.path.isabs(rv.call_args[0][0][0]))
            self.assertIn("npm_config_store_dir", got["vars"])
            self.assertNotIn("pnpm_config_store_dir", got["vars"])
            sl._VERSIONS.clear()
            with self.sandbox(), self.blocked(""):
                self.plan(["pnpm", "install"])
            self.assertEqual(rv.call_count, 1)                            # kept in Studio Lock's home
        try:
            rel = os.path.relpath(d)
        except ValueError:                                                # Windows: another drive, no relative path
            return
        with mock.patch.dict(os.environ, {"PATH": rel}), mock.patch.object(
                sl, "_run_version", return_value="10.4.1\n") as rv, self.sandbox(), self.blocked(""):
            sl._VERSIONS.clear()
            os.remove(sl.path(sl.TOOL_VERSIONS))
            self.plan(["pnpm", "install"])
            self.assertEqual(rv.call_count, 0)                            # never a relative path


class KeptPlacesStayInside(Case):
    """Check 3: a recorded or built place outside .studio-lock/cache is never used."""
    def plant(self, keep):
        os.makedirs(os.path.join(self.w, ".studio-lock"), exist_ok=True)
        with open(os.path.join(self.w, ".studio-lock", "sandbox.json"), "w") as f:
            json.dump({"keep": keep}, f)

    def test_planted_paths(self):
        self.write("package.json", '{"packageManager": "pnpm@10.0.0"}')
        os.makedirs(os.path.join(self.w, "src"))
        self.plant({"pnpm/store": {"path": ".studio-lock/../src"}, "huggingface/hub": {"path": ".studio-lock/../"}})
        self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})
        self.assertEqual(self.plan(["make", "test"])["vars"], {})
        self.plant({"pnpm/store": {"path": ".studio-lock/../../outside"}})
        self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})
        self.assertFalse(os.path.exists(os.path.join(self.home, "outside")))
        self.write("node_modules/.modules.yaml", "storeDir: %s/.studio-lock/../src/v10\n" % self.w)
        self.plant({})
        self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})

    def test_a_kept_place_gets_its_gitignore_first(self):
        self.write("package.json", '{"packageManager": "pnpm@10.0.0"}')
        self.plant({"pnpm/store": {"path": ".studio-lock/cache/pnpm/store"}})
        got = self.plan(["pnpm", "install"])
        self.assertEqual(got["kept"], ["pnpm/store"])
        self.assertTrue(os.path.isfile(os.path.join(self.w, ".studio-lock", ".gitignore")))


class ProbesStayHome(Case):
    """Check 4: nothing is probed outside the home folder or in a folder of secrets."""
    def test_outside_home_and_secrets(self):
        out = os.path.join(self.home, "elsewhere")
        os.makedirs(out)
        self.assertIsNone(sl._writable(out))
        self.assertEqual(os.listdir(out), [])
        os.makedirs(os.path.join(self.h, ".ssh"))
        self.assertIsNone(sl._writable(os.path.join(self.h, ".ssh", "x")))
        self.assertEqual(os.listdir(os.path.join(self.h, ".ssh")), [])

    def test_a_store_outside_home_is_explained_not_probed(self):
        self.write("package.json", '{"packageManager": "pnpm@10.0.0"}')
        ext = os.path.join(self.home, "ext-store")
        os.makedirs(ext)
        self.write("node_modules/.modules.yaml", "storeDir: %s/v10\n" % ext)
        made, real = [], os.open

        def spy(p, *a, **k):
            if ".studio-lock-probe-" in str(p):
                made.append(p)
            return real(p, *a, **k)
        with self.sandbox(), mock.patch.object(sl.os, "open", spy):
            got = self.plan(["pnpm", "install"])
        self.assertNotIn("pnpm/store", got["moved"])
        self.assertEqual([x for x in made if not sl._inside(os.path.realpath(x), self.h)], [])
        asked = []
        with self.sandbox(), mock.patch.object(sl, "_writable", side_effect=lambda f: asked.append(f) or False):
            self.plan(["pnpm", "install"])
        self.assertEqual([x for x in asked if not sl._inside(os.path.realpath(x), self.h)], [])   # not even asked


class CatalogConfigFiles(Case):
    """Check 5: a catalog.json config entry names a file in the project, nothing else."""
    def test_only_plain_project_files(self):
        got = sl._cache_groups_from([{"name": "c", "config": [
            "posix:~/.ssh/config:Host", "x:../../../etc/passwd:root", "linux:../../etc/passwd:root",
            "/etc/passwd:root", "%HOME%/x:y", "sub/dir.toml:k", "..:k", ".:k", "...:k", "mytool.toml:cache",
            "~/.npmrc:cache"]}])
        self.assertEqual(got[0]["config"], ["mytool.toml:cache"])
        self.assertFalse(sl._config_sets("linux:../../../../../../etc/passwd:root", self.w))


class NoArgumentsKept(Case):
    """Check 6: the failed install is kept as the tool and its subcommand, never an argument."""
    def test_tool_and_subcommand_only(self):
        self.assertEqual(sl._command_of("pnpm", sl.words(["pnpm", "--dir", "./packages/App", "install"])),
                         "pnpm install")
        cmd = ["npm", "ci", "--//registry.npmjs.org/:_authToken=SECRETVALUE"]
        self.assertEqual(sl._command_of("npm", sl.words(cmd)), "npm ci")
        npm = ("npm ERR! code EACCES\nnpm ERR! path %s/.npm/_cacache/tmp/9f\n" % self.h).encode()
        with self.blocked(""):
            hit = sl.explain_failure(1, npm, [], [], CFG, owner="codex", cwd=self.w)
        sl.note_sandbox("codex", 1, hit, {"cache_words": sl.words(cmd)}, cwd=self.w)
        with open(sl.path(sl.SANDBOX_HOME_STATE), encoding="utf-8") as f:
            self.assertNotIn("secret", f.read().lower())


class WordsOfTheSecondCheck(Case):
    """Checks 7 and 8: the start line's wording, and what agents read about pnpm run indirectly."""
    def test_words(self):
        self.assertIn("a sandbox or file permissions", sl.CACHE_LINE)
        for w in ("npm run", "ERR_PNPM_UNEXPECTED_STORE", "storeDir: .studio-lock/cache/pnpm/store"):
            self.assertIn(w, sl.AGENT_HELP)


# ---------------------------------------------------------------- the final check of 2fb0f17

class NoLinkedCacheFolder(Case):
    """Check 1: .studio-lock or its cache folder as a link, even to a folder inside the project, is never used."""
    @unittest.skipIf(sl.IS_WIN, "symbolic links need extra rights on Windows")
    def test_links_inside_the_project(self):
        self.write("package.json", '{"packageManager": "pnpm@10.0.0"}')
        os.makedirs(os.path.join(self.w, ".studio-lock"))
        os.makedirs(os.path.join(self.w, "src"))
        os.symlink(os.path.join(self.w, "src"), os.path.join(self.w, ".studio-lock", "cache"))
        with self.sandbox(), self.blocked(""):
            self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})
        self.assertEqual(os.listdir(os.path.join(self.w, "src")), [])
        self.write(".studio-lock/sandbox.json", json.dumps({"keep": {"pnpm/store": {
            "path": ".studio-lock/cache/pnpm/store"}}}))
        self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})   # a kept place through the link: refused
        self.assertIsNone(sl._kept_path(self.w, ".studio-lock/cache/pnpm/store"))
        os.remove(os.path.join(self.w, ".studio-lock", "cache"))
        os.makedirs(os.path.join(self.w, "real"))
        shutil.rmtree(os.path.join(self.w, ".studio-lock"))
        os.symlink(os.path.join(self.w, "real"), os.path.join(self.w, ".studio-lock"))   # the folder itself
        with self.sandbox(), self.blocked(""):
            self.assertEqual(self.plan(["pnpm", "install"])["vars"], {})
        self.assertEqual(os.listdir(os.path.join(self.w, "real")), [])


class ShellScriptsAndLaunchers(Case):
    """Checks 2 and 3: quotes, a shell's own options, launcher options with values, pipx run."""
    def test_heads(self):
        H = sl.command_heads
        self.assertEqual(H(["bash", "-c", "git commit -m 'fix; pnpm install'"]), ["bash", "git"])
        self.assertEqual(H(["bash", "-c", 'echo "a && pnpm i"']), ["bash", "echo"])
        self.assertEqual(H(["bash", "build.sh", "-c", "pnpm install"]), ["bash"])     # a script's -c, not the shell's
        self.assertEqual(H(["bash", "-lc", "FOO=1 pnpm i; echo done"]), ["bash", "pnpm", "echo"])
        self.assertEqual(H(["cmd", "/c", "pnpm install"]), ["cmd", "pnpm"])
        self.assertEqual(H(["sh", "-c", "'unterminated pnpm"]), ["sh"])
        self.assertEqual(H(['"C:\\Program Files\\nodejs\\pnpm.cmd"', "install"]), ["pnpm"])
        self.assertEqual(H(["env", "-u", "FOO", "pnpm", "i"]), ["env", "pnpm"])
        self.assertEqual(H(["nice", "-n", "10", "pnpm", "i"]), ["nice", "pnpm"])
        self.assertEqual(H(["sudo", "-u", "bob", "pnpm", "i"]), ["sudo", "pnpm"])
        self.assertEqual(H(["npx", "-y", "pnpm", "install"]), ["npx", "pnpm"])
        self.assertEqual(H(["pipx", "run", "poetry", "install"]), ["pipx", "poetry"])
        self.assertLess(len(H(["bash", "-c", ";".join(["pnpm i"] * 100000)])), 100)


class YarnSwitch(Case):
    """Check 4: YARN_ENABLE_GLOBAL_CACHE is a boolean."""
    def test_true_one_yes_are_the_default(self):
        self.write("package.json", '{"packageManager": "yarn@4.0.0"}')
        for v, moves in (("true", True), ("1", True), ("yes", True), ("TRUE", True), ("false", False), ("0", False)):
            with self.sandbox(), self.blocked(""), mock.patch.dict(os.environ, {"YARN_ENABLE_GLOBAL_CACHE": v}):
                self.assertEqual("yarn/berry" in self.plan(["yarn", "install"])["moved"], moves, v)


class VersionFile(Case):
    """Check 5: the version run's output file is made safely, and a failure isn't kept when there's no home yet."""
    def test_mkstemp_and_no_home(self):
        import tempfile
        exe_ = os.path.join(self.home, "pnpm")
        with open(exe_, "w") as f:
            f.write("x")
        os.makedirs(sl.home_dir(), exist_ok=True)
        real, made = tempfile.mkstemp, []

        def mkstemp(*a, **k):
            got = real(*a, **k)
            made.append(got[1])
            return got
        with mock.patch.object(sl.shutil, "which", return_value=exe_), \
                mock.patch("tempfile.mkstemp", side_effect=mkstemp) as mk, \
                mock.patch.object(sl, "_run_version", return_value="10.2.0\n") as rv:
            self.assertEqual(sl._pnpm_installed_major(), 10)
        self.assertEqual(os.path.realpath(mk.call_args[1]["dir"]), os.path.realpath(sl.home_dir()))
        self.assertTrue(rv.called and made)                             # _run_version got the open file (agent id)
        self.assertFalse(os.path.exists(made[0]))                       # removed after
        gone = os.path.join(self.home, "no-home-yet")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": gone}), \
                mock.patch.object(sl.shutil, "which", return_value=exe_):
            sl._VERSIONS.clear()
            self.assertIsNone(sl._pnpm_installed_major())
            self.assertFalse(os.path.exists(os.path.join(gone, sl.TOOL_VERSIONS)))
            self.assertEqual(sl._VERSIONS, {})                         # tried again once the home exists

if __name__ == "__main__":
    unittest.main()
