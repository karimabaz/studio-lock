"""Studio Lock 4: tool caches a sandbox can't write (the failure explainer's sandbox_cache, the missing-module hint,
and the automatic move of a blocked cache inside the project). Run: python -m unittest discover tests"""
import datetime
import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402

CFG = {"resources": {}}

# What Codex's Windows sandbox user saw on Dec 17, 2026 (the account name changed): pnpm's store in the person's
# AppData can't be written, the import into node_modules fails, and every check after it misses tsc.
WIN_PNPM = (
    b" WARN  GET https://registry.npmjs.org/typescript error (EPERM). Will retry in 10 seconds.\r\n"
    b"Failed to write cafs file C:\\Users\\Karim Example\\AppData\\Local\\pnpm\\store\\v11\\files\\3f\\0a1b2c9d"
    b"-index.json: Access is denied. (os error 5)\r\n"
    b" ERR_PNPM_LINKING_FAILED  Error: failed to import \"C:\\Users\\Karim Example\\AppData\\Local\\pnpm\\store\\v11"
    b"\\files\\aa\\bbcc\" to \"C:\\B7 Collective\\- Apps\\Crescent Lands\\node_modules\\.pnpm\\typescript@5.7.2\\"
    b"node_modules\\typescript\\lib\\tsc.js\": Access is denied. (os error 5)\r\n")
WIN_CWD = "C:\\B7 Collective\\- Apps\\Crescent Lands"
WIN_TSC = (b"node:internal/modules/cjs/loader:1228\r\n  throw err;\r\n  ^\r\n\r\nError: Cannot find module 'C:\\B7 "
           b"Collective\\- Apps\\Crescent Lands\\node_modules\\typescript\\bin\\tsc'\r\n"
           b"    at Module._resolveFilename (node:internal/modules/cjs/loader:1225:15)\r\n")

MAC = {
    "pnpm": b" ERR_PNPM_EPERM  EPERM: operation not permitted, mkdir '/Users/karim/Library/pnpm/store/v10/files/1a'\n",
    "npm": b"npm error code EPERM\nnpm error syscall mkdir\nnpm error path /Users/karim/.npm/_cacache/index-v5/1a\n"
           b"npm error errno -1\nnpm error Error: EPERM: operation not permitted, mkdir "
           b"'/Users/karim/.npm/_cacache/index-v5/1a'\n",
    "pip": b"ERROR: Could not install packages due to an OSError: [Errno 1] Operation not permitted: "
           b"'/Users/karim/Library/Caches/pip/http-v2/a/b'\n",
    "cargo": b"error: failed to open: /Users/karim/.cargo/registry/.package-cache\n\nCaused by:\n"
             b"  Operation not permitted (os error 1)\n",
}
LINUX = {
    "pnpm": b" ERR_PNPM_EACCES  EACCES: permission denied, mkdir '/home/karim/.local/share/pnpm/store/v10'\n",
    "npm": b"npm ERR! code EACCES\nnpm ERR! syscall open\nnpm ERR! path /home/karim/.npm/_cacache/tmp/9f\n"
           b"npm ERR! errno -13\nnpm ERR! Your cache folder contains root-owned files\n",
    "pip": b"ERROR: Could not install packages due to an OSError: [Errno 13] Permission denied: "
           b"'/home/karim/.cache/pip/http-v2/1/2'\nCheck the permissions.\n",
    "cargo": b"error: failed to download `serde v1.0.215`\n\nCaused by:\n  failed to create directory "
             b"`/home/karim/.cargo/registry/cache/index.crates.io-6f17d22bba15001f`\n\nCaused by:\n"
             b"  Permission denied (os error 13)\n",
}
WIN_OTHER = {
    "pip": b"ERROR: Could not install packages due to an OSError: [WinError 5] Access is denied: "
           b"'C:\\\\Users\\\\Karim\\\\AppData\\\\Local\\\\pip\\\\cache\\\\http-v2\\\\a'\r\n",
    "npm": b"npm error code EPERM\r\nnpm error syscall mkdir\r\nnpm error path C:\\Users\\Karim\\AppData\\Local\\npm-cache"
           b"\\_cacache\r\nnpm error errno -4048\r\n",
    "cargo": b"error: failed to open: C:\\Users\\Karim\\.cargo\\registry\\.package-cache\r\n\r\nCaused by:\r\n"
             b"  Access is denied. (os error 5)\r\n",
}


class Explain(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)

    def explain(self, text, cwd, **kw):
        return sl.explain_failure(1, text, [], [], dict(CFG, **kw.pop("cfg", {})), cwd=cwd, **kw)

    def test_the_real_windows_pnpm_failure(self):
        hit = self.explain(WIN_PNPM, WIN_CWD, owner="codex")
        self.assertEqual(hit["why_code"], "sandbox_cache")
        self.assertEqual(hit["tool"], "pnpm")
        self.assertIn("AppData\\Local", hit["evidence"])
        self.assertIn("Access is denied", hit["evidence"])
        self.assertIn(".studio-lock/cache/pnpm", hit["next"])
        self.assertIn("Rerun the install once before any other check", hit["next"])
        self.assertIn("Don't loosen the sandbox or switch to full access", hit["next"])
        self.assertIn("disk space", hit["next"])
        text = json.dumps(hit)
        for name in ("Karim", "Example", "Users"):                    # the kind of place, never the account
            self.assertNotIn(name, text)

    def test_mac_and_linux_equivalents(self):
        for logs, cwd, place in ((MAC, "/Users/karim/code/app", ("~/Library", "the home folder")),
                                 (LINUX, "/home/karim/code/app", ("~/.local", "~/.cache", "the home folder")),
                                 (WIN_OTHER, "C:\\code\\app", ("AppData\\Local", "the home folder"))):
            for tool, text in logs.items():
                hit = self.explain(text, cwd, owner="a")
                self.assertIsNotNone(hit, (tool, text))
                self.assertEqual((hit["why_code"], hit["tool"]), ("sandbox_cache", tool), text)
                self.assertTrue(any(p in hit["evidence"] for p in place), hit["evidence"])
                self.assertNotIn("karim", json.dumps(hit).lower())

    def test_the_fix_names_each_tools_own_setting(self):
        off = {"cfg": {"cache_redirect": False}}
        pn = self.explain(WIN_PNPM, WIN_CWD, **off)["next"]
        for w in ("pnpm_config_store_dir", "npm_config_store_dir", "packageImportMethod to copy", "gitignored",
                  "automatic fix is off", "Don't loosen the sandbox"):
            self.assertIn(w, pn)
        self.assertIn("npm_config_cache", self.explain(LINUX["npm"], "/w", **off)["next"])
        self.assertIn("PIP_CACHE_DIR, or pass --cache-dir", self.explain(LINUX["pip"], "/w", **off)["next"])
        cargo = self.explain(LINUX["cargo"], "/w")["next"]           # never moved: credentials live there
        self.assertIn("CARGO_HOME", cargo)
        self.assertIn("CARGO_TARGET_DIR", cargo)
        self.assertNotIn("Studio Lock now points", cargo)
        gradle = self.explain(b"Could not create service of type FileHasher.\n> Could not create directory "
                              b"'/home/k/.gradle/caches/8.10' (Permission denied)\n", "/w")
        self.assertEqual(gradle["tool"], "gradle")
        self.assertIn("GRADLE_USER_HOME", gradle["next"])

    def test_a_permission_error_inside_the_project_is_not_a_cache_problem(self):
        cwd = "/home/karim/code/app"
        for text in (b"Error: EACCES: permission denied, open '/home/karim/code/app/dist/out.js'\n",
                     b"EPERM: operation not permitted, mkdir '/home/karim/code/app/.npm/_cacache'\n",
                     b"Error: EACCES: permission denied, open '/etc/hosts'\n"):
            self.assertIsNone(self.explain(text, cwd, owner="a"), text)
        self.assertIsNone(self.explain(b"Failed to write C:\\proj\\node_modules\\x: Access is denied. (os error 5)\n",
                                       "C:\\proj"))

    def test_the_existing_causes_still_come_first(self):
        hit = self.explain(b"write error: No space left on device\n" + LINUX["pip"], "/w")
        self.assertEqual(hit["why_code"], "disk_full")


class Chained(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)
        self.w = os.path.join(self.home, "proj")
        os.makedirs(self.w)

    def fail(self, owner="codex", tool_text=WIN_PNPM):
        hit = sl.explain_failure(1, tool_text, [], [], CFG, owner=owner, cwd=WIN_CWD)
        sl.note_sandbox(owner, 1, hit, {"cache_command": "pnpm install"}, cwd=self.w)
        return hit

    def explain(self, text, owner="codex"):
        return sl.explain_failure(1, text, [], [], CFG, owner=owner, cwd=self.w)

    def test_a_missing_module_after_a_blocked_install_names_the_install(self):
        self.assertIsNone(self.explain(WIN_TSC))                       # nothing failed here before
        self.fail()
        hit = self.explain(WIN_TSC)
        self.assertEqual(hit["why_code"], "sandbox_cache_after")
        self.assertIn("root cause", hit["why"])
        self.assertIn("pnpm install", hit["next"])
        self.assertNotIn("Crescent", json.dumps(hit))                 # the kind of error, never its path
        self.assertIsNone(self.explain(WIN_TSC, owner="someone-else"))  # only the same owner's install
        self.assertIsNone(self.explain(b"AssertionError: 2 != 3"))

    def test_command_not_found_counts_only_in_a_node_project(self):
        self.fail()
        self.assertIsNone(self.explain(b"sh: 1: tsc: not found\n"))
        with open(os.path.join(self.w, "package.json"), "w") as f:
            f.write("{}")
        self.assertEqual(self.explain(b"sh: 1: tsc: not found\n")["why_code"], "sandbox_cache_after")
        self.assertEqual(self.explain(b"'tsc' is not recognized as an internal or external command,\r\n")[
            "why_code"], "sandbox_cache_after")

    def test_python_module_missing_inside_a_venv(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("VIRTUAL_ENV", None)
        self.fail(tool_text=LINUX["pip"])
        text = b"Traceback (most recent call last):\nModuleNotFoundError: No module named 'requests'\n"
        self.assertIsNone(self.explain(text))                          # no venv here
        os.makedirs(os.path.join(self.w, ".venv"))
        self.assertEqual(self.explain(text)["why_code"], "sandbox_cache_after")
        self.assertIsNone(self.explain(WIN_TSC))                       # a pip install doesn't explain node

    def test_a_good_run_of_that_tool_clears_it_and_an_old_one_expires(self):
        self.fail()
        sl.note_sandbox("codex", 0, None, {"cache_tools": ["npm"]}, cwd=self.w)   # another tool: kept
        self.assertIsNotNone(self.explain(WIN_TSC))
        sl.note_sandbox("codex", 0, None, {"cache_tools": ["pnpm"]}, cwd=self.w)
        self.assertIsNone(self.explain(WIN_TSC))
        self.fail()
        p = os.path.join(self.w, ".studio-lock", "sandbox.json")
        with open(p) as f:
            st = json.load(f)
        st["owners"]["codex"]["failed"]["time"] = sl.iso(sl.now() - datetime.timedelta(hours=13))
        sl.write_json(p, st)
        self.assertIsNone(self.explain(WIN_TSC))
        self.assertIn("pnpm", st["owners"]["codex"]["blocked"])        # still checked on the next jobs


class Writable(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.h = os.path.join(self.home, "person")
        os.makedirs(os.path.join(self.h, "AppData", "Local"))
        p = mock.patch.dict(os.environ, {"HOME": self.h, "USERPROFILE": self.h})
        p.start()
        self.addCleanup(p.stop)

    def test_a_probe_file_is_made_and_removed_and_nothing_else_is_touched(self):
        keep = os.path.join(self.h, "AppData", "Local", "existing.txt")
        with open(keep, "w") as f:
            f.write("mine")
        before = sorted(os.listdir(os.path.join(self.h, "AppData", "Local")))
        self.assertTrue(sl._writable(os.path.join(self.h, "AppData", "Local", "pnpm", "store")))  # made later
        self.assertEqual(sorted(os.listdir(os.path.join(self.h, "AppData", "Local"))), before)
        with open(keep) as f:
            self.assertEqual(f.read(), "mine")
        self.assertFalse(os.path.exists(os.path.join(self.h, "AppData", "Local", "pnpm")))

    def test_permission_errors_mean_blocked_others_mean_unknown(self):
        real = os.open
        for err, want in ((PermissionError(errno.EACCES, "Access is denied"), False),
                          (OSError(errno.EROFS, "Read-only file system"), False),
                          (OSError(errno.EPERM, "Operation not permitted"), False),
                          (OSError(errno.ENOSPC, "No space left"), None)):
            def fake(p, *a, **k):
                if ".studio-lock-probe-" in p:
                    raise err
                return real(p, *a, **k)
            with mock.patch.object(sl.os, "open", fake):
                self.assertIs(sl._writable(os.path.join(self.h, ".npm")), want, err)

    def test_never_above_the_home_folder(self):
        self.assertIsNone(sl._writable(os.path.join(self.home, "elsewhere", "cache")))


class Redirect(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TOOLS.clear()
        sl._PROBED.clear()
        self.addCleanup(sl._TOOLS.clear)
        self.addCleanup(sl._PROBED.clear)
        self.w = os.path.join(self.home, "proj")
        os.makedirs(self.w)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in list(os.environ):                                     # this computer's own settings stay out
            if sl.CACHE_FIELDS["cache_vars"].match(k) or k in sl.SANDBOX_MARKERS + sl.PNPM_COPY + (
                    "STUDIO_LOCK_CACHE_REDIRECT",):
                os.environ.pop(k)
        p = mock.patch.object(sl, "_other_user", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def plan(self, cmd, owner="codex", on=True, blocked=False):
        with mock.patch.object(sl, "_writable", return_value=not blocked) as w:
            got = sl.cache_plan(cmd, owner, on, cwd=self.w)
        return got, w

    def test_no_check_at_all_on_a_normal_computer(self):
        got, w = self.plan(["pnpm", "install"], blocked=True)
        self.assertEqual(w.call_count, 0)
        self.assertEqual((got["matched"], got["tools"], got["vars"]), (["pnpm"], [], {}))
        self.assertFalse(os.path.exists(os.path.join(self.w, ".studio-lock")))
        got, w = self.plan(["python", "-m", "pytest"], blocked=True)
        self.assertEqual((w.call_count, got["matched"]), (0, []))

    def test_set_only_when_blocked_and_never_over_a_value_already_set(self):
        with mock.patch.dict(os.environ, {"CODEX_SANDBOX": "seatbelt"}):
            got, w = self.plan(["pnpm", "install"])
            self.assertGreater(w.call_count, 0)
            self.assertEqual(got["vars"], {})                          # writable: nothing changes
            sl._PROBED.clear()
            got, _ = self.plan(["pnpm.cmd", "install", "--frozen-lockfile"], blocked=True)
            self.assertEqual(got["tools"], ["pnpm"])
            local = os.path.join(os.path.realpath(self.w), ".studio-lock", "cache", "pnpm")
            self.assertEqual(got["vars"], {"pnpm_config_store_dir": os.path.join(local, "store_dir"),
                                           "npm_config_store_dir": os.path.join(local, "store_dir"),
                                           "pnpm_config_cache_dir": os.path.join(local, "cache_dir"),
                                           "npm_config_cache_dir": os.path.join(local, "cache_dir")})
            self.assertTrue(os.path.isdir(os.path.join(local, "store_dir")))
            env = sl.job_env(cache=dict(got["vars"], PIP_CACHE_DIR="/x"))
            self.assertEqual(env["pnpm_config_store_dir"], os.path.join(local, "store_dir"))
            with mock.patch.dict(os.environ, {"PIP_CACHE_DIR": "/agents/own"}):
                self.assertEqual(sl.job_env(cache={"PIP_CACHE_DIR": "/x"})["PIP_CACHE_DIR"], "/agents/own")
            sl._PROBED.clear()
            with mock.patch.dict(os.environ, {"npm_config_store_dir": "D:\\store"}):   # the agent chose one
                self.assertEqual(self.plan(["pnpm", "install"], blocked=True)[0]["tools"], [])
            sl._PROBED.clear()
            with open(os.path.join(self.w, "pnpm-workspace.yaml"), "w") as f:
                f.write("packages: []\nstoreDir: ../.pnpm-store\n")    # the project chose one
            self.assertEqual(self.plan(["pnpm", "install"], blocked=True)[0]["tools"], [])

    def test_the_folder_gets_its_own_gitignore_once(self):
        d = sl.local_dir(self.w)
        g = os.path.join(d, ".gitignore")
        with open(g) as f:
            self.assertIn("\n*\n", f.read())
        with open(g, "a") as f:
            f.write("# kept\n")
        self.assertEqual(sl.local_dir(self.w), d)
        with open(g) as f:
            self.assertTrue(f.read().endswith("# kept\n"))           # never rewritten
        git = shutil.which("git")
        if git:
            subprocess.run([git, "init", "-q", self.w], check=True)
            os.makedirs(os.path.join(d, "cache", "pnpm"))
            open(os.path.join(d, "cache", "pnpm", "f"), "w").close()
            out = subprocess.run([git, "-C", self.w, "status", "--porcelain", "--untracked-files=all"],
                                 capture_output=True, text=True).stdout
            self.assertNotIn(".studio-lock", out)
        self.assertIsNone(sl.local_dir(os.path.expanduser("~")))      # never in the home folder itself

    @unittest.skipIf(sl.IS_WIN, "symbolic links need extra rights on Windows")
    def test_nothing_is_written_outside_the_working_folder_through_a_link(self):
        out = os.path.join(self.home, "outside")
        os.makedirs(out)
        d = sl.local_dir(self.w)
        os.symlink(out, os.path.join(d, "cache"))
        with mock.patch.dict(os.environ, {"CODEX_SANDBOX": "seatbelt"}):
            self.assertEqual(self.plan(["pnpm", "install"], blocked=True)[0]["vars"], {})
        self.assertEqual(os.listdir(out), [])
        shutil.rmtree(d)
        os.symlink(out, d)                                             # the folder itself is a link
        sl._PROBED.clear()
        with mock.patch.dict(os.environ, {"CODEX_SANDBOX": "seatbelt"}):
            self.assertEqual(self.plan(["pnpm", "install"], blocked=True)[0]["tools"], [])
        self.assertEqual(os.listdir(out), [])

    def test_each_tools_settings_are_cache_only(self):
        t = {x["name"]: x for x in sl.tools()}
        want = {"pnpm": ["pnpm_config_store_dir", "npm_config_store_dir", "pnpm_config_cache_dir",
                         "npm_config_cache_dir"],
                "npm": ["npm_config_cache"], "yarn": ["YARN_CACHE_FOLDER", "YARN_GLOBAL_FOLDER"],
                "bun": ["BUN_INSTALL_CACHE_DIR"], "pip": ["PIP_CACHE_DIR"], "uv": ["UV_CACHE_DIR"],
                "poetry": ["POETRY_CACHE_DIR"], "go": ["GOMODCACHE", "GOCACHE"],
                "nuget": ["NUGET_PACKAGES", "NUGET_HTTP_CACHE_PATH", "NUGET_PLUGINS_CACHE_PATH"],
                "huggingface": ["HF_HUB_CACHE", "HF_XET_CACHE", "HF_ASSETS_CACHE"],
                "playwright": ["PLAYWRIGHT_BROWSERS_PATH"], "electron": ["electron_config_cache"],
                "cargo": [], "gradle": [], "maven": []}
        for name, vs in want.items():
            self.assertEqual(t[name]["cache_vars"], vs, name)
            self.assertTrue(t[name]["caches"] and t[name]["cache_fix"] and t[name]["cache_for"], name)
            for v in vs:
                self.assertRegex(v, sl.CACHE_FIELDS["cache_vars"])
        every = {v for x in sl.tools() for v in x["cache_vars"]}
        for home in ("CARGO_HOME", "GRADLE_USER_HOME", "HF_HOME", "MAVEN_OPTS", "PATH", "NUGET_CONFIG"):
            self.assertNotIn(home, every)
        self.assertEqual(sl.PNPM_COPY, ("pnpm_config_package_import_method", "npm_config_package_import_method"))
        for name in ("pnpm", "npm", "pip", "go"):                      # these entries never name a process
            self.assertIsNone(sl.tool_of(name + " install"), name)

    def test_a_catalog_file_can_add_a_tool_but_only_cache_settings(self):
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [
            {"name": "mytool", "cache_for": ["mytool"], "caches": ["~/.mytool/cache", "/etc", "~/../../etc",
                                                                   "C:\\Windows"],
             "cache_vars": ["MYTOOL_CACHE_DIR", "PATH", "NODE_OPTIONS", "CARGO_HOME", "LD_PRELOAD"],
             "cache_fix": "set MYTOOL_CACHE_DIR"}]})
        sl._TOOLS.clear()
        t = {x["name"]: x for x in sl.tools()}["mytool"]
        self.assertEqual(t["caches"], ["~/.mytool/cache"])
        self.assertEqual(t["cache_vars"], ["MYTOOL_CACHE_DIR"])
        self.assertIsNone(sl.tool_of("mytool run"))
        with mock.patch.dict(os.environ, {"CODEX_SANDBOX": "seatbelt"}):
            self.assertEqual(self.plan(["mytool", "fetch"], blocked=True)[0]["tools"], ["mytool"])

    def test_the_off_switch(self):
        self.assertTrue(sl.cache_redirect_on({}))
        self.assertFalse(sl.cache_redirect_on({"cache_redirect": False}))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_CACHE_REDIRECT": "0"}):
            self.assertFalse(sl.cache_redirect_on({}))
        with mock.patch.dict(os.environ, {"CODEX_SANDBOX": "seatbelt"}):
            got, w = self.plan(["pnpm", "install"], on=False, blocked=True)
        self.assertEqual((got["tools"], w.call_count), ([], 0))

    def test_after_a_failure_here_the_next_jobs_are_checked_and_pnpm_may_copy(self):
        hit = sl.explain_failure(1, WIN_PNPM, [], [], CFG, owner="codex", cwd=self.w)
        sl.note_sandbox("codex", 1, hit, {}, cwd=self.w)
        got, _ = self.plan(["node", "build.js"], blocked=True)        # no marker, same user: still checked
        self.assertEqual(got["tools"], ["pnpm"])
        self.assertNotIn("pnpm_config_package_import_method", got["vars"])
        store = os.path.join(self.w, ".studio-lock", "cache", "pnpm", "store_dir", "v11", "files", "aa", "bb")
        text = ('failed to import "%s" to "%s": Access is denied. (os error 5)\n' % (
            store, os.path.join(self.w, "node_modules", ".pnpm", "x"))).encode()
        hit = sl.explain_failure(1, text, [], [], CFG, owner="codex", cwd=self.w, redirect=["pnpm"])
        self.assertEqual((hit["why_code"], hit["tool"], hit["copy"]), ("sandbox_cache", "pnpm", True))
        self.assertIn("packageImportMethod to copy", hit["next"])
        sl.note_sandbox("codex", 1, hit, {}, cwd=self.w)
        sl._PROBED.clear()
        got, _ = self.plan(["pnpm", "install"], blocked=True)
        self.assertEqual(got["vars"]["pnpm_config_package_import_method"], "copy")
        self.assertEqual(got["vars"]["npm_config_package_import_method"], "copy")
        self.assertEqual(self.plan(["pnpm", "install"], owner="other", blocked=True)[0]["tools"], [])

    def test_disk_report_counts_the_moved_caches(self):
        c = os.path.join(sl.local_dir(self.w), "cache", "pnpm")
        os.makedirs(c)
        with open(os.path.join(c, "big"), "wb") as f:
            f.truncate(12 * 2 ** 20)
        items = sl.disk_items([self.w])["items"]
        got = [x for x in items if x["path"] == os.path.join(os.path.realpath(self.w), ".studio-lock", "cache")
               or x["path"] == os.path.join(self.w, ".studio-lock", "cache")]
        self.assertEqual(len(got), 1, items)
        self.assertEqual(got[0]["kind"], "cache")

    def test_metrics_count_the_cause_and_the_moves(self):
        rows = [{"kind": "released", "owner": "codex", "outcome": "failed", "why": "sandbox_cache",
                 "held_minutes": 1.0},
                {"kind": "released", "owner": "codex", "outcome": "ok", "cache_redirect": ["pnpm"],
                 "held_minutes": 1.0},
                {"kind": "released", "owner": "codex", "outcome": "failed", "held_minutes": 1.0}]
        m = sl._metric_row("all", sl.metrics_compute(rows)["combined"], "combined")
        self.assertEqual(m["failed_by_cause"], {"sandbox_cache": 1, "unexplained": 1})
        self.assertEqual(m["cache_redirected_jobs"], 1)


class EndToEnd(Base):
    """Through `run`: the move, what the agent is told, the history field, and the explanation after a failure."""
    def setUp(self):
        super().setUp()
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [
            {"name": "mytool", "cache_for": ["python", "python3", "py", os.path.basename(sys.executable).lower()
                                             .replace(".exe", "")],
             "caches": ["~/.mytool"], "cache_vars": ["MYTOOL_CACHE_DIR"], "cache_fix": "set MYTOOL_CACHE_DIR"}]})

    def sandbox_env(self, **more):
        return self.v4(CODEX_SANDBOX="seatbelt", STUDIO_LOCK_FAKE_CACHE_BLOCKED="mytool,pnpm", **more)

    def test_a_blocked_cache_goes_inside_the_project_and_the_history_says_so(self):
        code, out = self.cli("run", "--json", "--owner", "codex", "--", sys.executable, "-c",
                             "import os; print('SEEN', os.environ.get('MYTOOL_CACHE_DIR'))", env=self.sandbox_env())
        self.assertEqual(code, 0, out)
        want = os.path.join(os.path.realpath(self.cwd), ".studio-lock", "cache", "mytool", "mytool_cache_dir")
        self.assertIn("SEEN " + want, out)
        self.assertIn('"state": "cache_redirect"', out)
        self.assertTrue(os.path.isfile(os.path.join(self.cwd, ".studio-lock", ".gitignore")))
        rows = [r for r in self.rows("released") if r.get("owner") == "codex"]
        self.assertEqual(rows[-1].get("cache_redirect"), ["mytool"])
        code, out = self.cli("run", "--owner", "codex", "--", sys.executable, "-c",
                             "import os; print('SEEN', os.environ.get('MYTOOL_CACHE_DIR'))",
                             env=self.sandbox_env(STUDIO_LOCK_CACHE_REDIRECT="0"))
        self.assertIn("SEEN None", out)                               # the off switch

    def test_a_failed_install_is_explained_recorded_and_fixed_next_time(self):
        script = "import sys; sys.stderr.buffer.write(%r); sys.exit(1)" % WIN_PNPM
        code, out = self.cli("run", "--owner", "codex", "--", sys.executable, "-c", script,
                             env=self.v4())                              # no sandbox seen: nothing checked
        self.assertEqual(code, 1, out)
        self.assertIn("Why: the sandbox this agent runs in blocked a write to pnpm's cache", out)
        self.assertIn("Studio Lock now points pnpm's cache inside the project", out)
        said = [x for x in out.splitlines() if x.startswith("studio_lock:") and "Why:" in x]
        self.assertEqual(len(said), 1, out)
        self.assertNotIn("Karim", said[0])
        self.assertIn('"Access is denied writing pnpm\'s cache in AppData\\Local"', said[0])
        self.assertEqual([r.get("why") for r in self.rows("released")][-1], "sandbox_cache")
        code, out = self.cli("run", "--owner", "codex", "--", sys.executable, "-c",
                             "import os; print('SEEN', os.environ.get('pnpm_config_store_dir'))",
                             env=self.v4(STUDIO_LOCK_FAKE_CACHE_BLOCKED="pnpm"))
        self.assertIn(os.path.join(".studio-lock", "cache", "pnpm", "store_dir"), out)


if __name__ == "__main__":
    unittest.main()
