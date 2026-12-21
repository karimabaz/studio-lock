"""The rest of the person's actions on the page (Dec 19, 2026): stop a program left running, move an item of "Space you
could get back" to the system's trash (never deleted for good), stop one running job Studio Lock started, watch only
until a time, pin a waiting job's memory, devices, and Phone link on or off. Each needs the person's Yes in the Studio
Lock box; an agent's request alone does nothing; each is logged and audited. Run: python -m unittest discover tests."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_reorder_click import Click, sl, waiting  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

FAKE_PID = 987654


class Acts(Click):
    def act(self, body, session=None):
        return self.call("/api/act", dict(body, words="red fox"), session or self.session())

    def leftover(self):
        x = {"class": "dev server", "pid": FAKE_PID, "what": "node on port 5173", "memory_gb": 0.4, "note": "idle"}
        table = {FAKE_PID: (1, None, 0.4, "node server.js"), FAKE_PID + 1: (FAKE_PID, None, 0.1, "node child.js")}
        stopped = []
        real = sl.pid_start                              # Windows: subtree() counts a child only if it started after
        starts = {FAKE_PID: 100.0, FAKE_PID + 1: 101.0}   # its parent, and these two processes don't exist
        ps = [mock.patch.object(sl, "leaks", lambda t=None: [x]), mock.patch.object(sl, "proc_table", lambda: table),
              mock.patch.object(sl, "pid_start", lambda p: starts[p] if p in starts else real(p)),
              mock.patch.object(sl, "_stop_tree", lambda tree: stopped.append(sorted(tree)) or list(tree))]
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        return stopped

    def test_a_program_left_running_stops_only_after_yes(self):
        stopped = self.leftover()
        code, got = self.act({"do": "leftover", "pid": FAKE_PID})          # no box in a test: nothing stops
        self.assertEqual((code, got["error"]), (403, "no_screen"))
        b = self.box(say=False)
        self.assertEqual(self.act({"do": "leftover", "pid": FAKE_PID})[1]["error"], "no")
        self.assertEqual(stopped, [])
        os.remove(os.path.join(self.home, "mode-ask.json"))
        b = self.box(say=True)
        code, got = self.act({"do": "leftover", "pid": FAKE_PID})
        self.assertEqual(code, 200, got)
        self.assertEqual(stopped, [[FAKE_PID, FAKE_PID + 1]])
        self.assertIn("node on port 5173", b.asked[0][0])
        self.assertTrue(any("stopped node on port 5173" in a.get("what", "") for a in self.lines("audit.jsonl")))

    def test_never_a_booked_jobs_process(self):
        stopped = self.leftover()
        self.board(holds=[self.hold(2, pid=FAKE_PID)])
        self.box(say=True)
        code, got = self.act({"do": "leftover", "pid": FAKE_PID})
        self.assertEqual(code, 409)
        self.assertIn("booked or running", got["error"])
        self.assertEqual(stopped, [])

    def test_trash_moves_never_deletes(self):
        d = tempfile.mkdtemp(prefix="sl-trash-", dir=self.home)
        item = os.path.join(d, "build")
        os.makedirs(os.path.join(item, "out"))
        with open(os.path.join(item, "out", "a.bin"), "w") as f:
            f.write("x" * 100)
        sl._DISK_SEEN["report"] = (time.time(), {"items": [{"kind": "build", "path": item, "gb": 1.5}]})
        self.addCleanup(sl._DISK_SEEN.clear)
        moved = []
        real = sl.move_to_trash
        with mock.patch.object(sl, "move_to_trash", lambda p: moved.append(p) or real(p)):
            self.assertEqual(self.act({"do": "trash", "path": item})[1]["error"], "no_screen")
            self.box(say=True)
            if sys.platform.startswith("linux"):
                with mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.home, "data")}):
                    code, got = self.act({"do": "trash", "path": item})
                self.assertEqual(code, 200, got)
                files = os.path.join(self.home, "data", "Trash", "files", "build")
                self.assertTrue(os.path.exists(os.path.join(files, "out", "a.bin")))        # kept, in the trash
                self.assertTrue(os.path.exists(os.path.join(self.home, "data", "Trash", "info", "build.trashinfo")))
                self.assertFalse(os.path.exists(item))
        self.assertEqual(self.act({"do": "trash", "path": os.path.join(d, "not-listed")})[0], 404)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the freedesktop trash")
    def test_an_orphan_in_the_trash_is_never_overwritten(self):
        d = tempfile.mkdtemp(prefix="sl-trash-", dir=self.home)
        trash = os.path.join(self.home, "data2", "Trash")
        os.makedirs(os.path.join(trash, "files"))
        os.makedirs(os.path.join(trash, "info"))
        with open(os.path.join(trash, "files", "build"), "w") as f:   # an orphan: no .trashinfo of its name
            f.write("keep me")
        item = os.path.join(d, "build")
        with open(item, "w") as f:
            f.write("new")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.home, "data2")}):
            self.assertEqual(sl._trash_linux(item), (True, None))
        with open(os.path.join(trash, "files", "build")) as f:
            self.assertEqual(f.read(), "keep me")
        with open(os.path.join(trash, "files", "build.1")) as f:
            self.assertEqual(f.read(), "new")
        self.assertTrue(os.path.exists(os.path.join(trash, "info", "build.1.trashinfo")))
        self.assertFalse(os.path.exists(os.path.join(trash, "info", "build.trashinfo")))
        self.assertFalse(os.path.exists(item))

    def test_notes_worktrees_official_commands_and_model_manifests_never_go_to_the_trash(self):
        d = tempfile.mkdtemp(prefix="sl-trash-", dir=self.home)
        man = os.path.join(d, "models", "manifests", "registry.ollama.ai", "library", "llama", "8b")
        items = [{"kind": "note", "path": d, "gb": 0, "command": None},                      # the scan root
                 {"kind": "worktree", "path": os.path.join(d, "wt"), "gb": 3.0, "command": None},
                 {"kind": "cache", "path": os.path.join(d, "npm"), "gb": 2.0, "command": "npm cache clean --force"},
                 {"kind": "unused model", "path": man, "gb": 4.0, "command": None}]           # a name with no command
        sl._DISK_SEEN["report"] = (time.time(), {"items": items + [{"kind": "build", "path": os.path.join(d, "b"),
                                                                      "gb": 1.0, "command": None}]})
        self.addCleanup(sl._DISK_SEEN.clear)
        b = self.box(say=True)
        moved = []
        with mock.patch.object(sl, "move_to_trash", lambda p: moved.append(p) or (True, None)):
            for x in items:
                code, got = self.act({"do": "trash", "path": x["path"]})
                self.assertEqual((code, got["error"]), (409, "not_trash"), x)
                self.assertEqual(got.get("how"), x["command"])
                self.assertFalse(sl.disk_trash(x["path"])[0])
        self.assertEqual((moved, b.asked), ([], []))                    # refused before any box, nothing moved
        self.assertEqual([sl.trash_ok(x) for x in items], [False] * 4)
        with mock.patch.object(sl, "leaks", lambda t=None: []):
            got = sl.dashboard_cleanup(disk=True)["disk"]["items"]
        self.assertEqual([x["trash"] for x in got], [False, False, False, False, True])
        page = sl.DASHBOARD_HTML
        self.assertIn('x.trash ? "Move to " + TRASH : null', page)
        self.assertIn('cmdBox(x.command, "its own command")', page)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the freedesktop trash")
    def test_a_file_is_linked_into_the_trash_so_a_name_taken_meanwhile_is_never_overwritten(self):
        import errno
        d = tempfile.mkdtemp(prefix="sl-trash-", dir=self.home)
        trash = os.path.join(self.home, "data3", "Trash")
        item = os.path.join(d, "build")
        with open(item, "w") as f:
            f.write("new")
        real = os.link
        taken = []

        def link(src, dst, **kw):                        # another program takes the first name just in time
            if not taken:
                taken.append(dst)
                with open(dst, "w") as f:
                    f.write("theirs")
            return real(src, dst, **kw)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.home, "data3")}), \
                mock.patch.object(sl.os, "link", link):
            self.assertEqual(sl._trash_linux(item), (True, None))
        with open(os.path.join(trash, "files", "build")) as f:
            self.assertEqual(f.read(), "theirs")
        with open(os.path.join(trash, "files", "build.1")) as f:
            self.assertEqual(f.read(), "new")
        self.assertFalse(os.path.exists(os.path.join(trash, "info", "build.trashinfo")))
        self.assertFalse(os.path.exists(item))
        with open(item, "w") as f:                       # a drive without hard links: moved all the same
            f.write("again")

        def no_link(src, dst, **kw):
            raise OSError(errno.EPERM, "no hard links here")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.home, "data3")}), \
                mock.patch.object(sl.os, "link", no_link):
            self.assertEqual(sl._trash_linux(item), (True, None))
        with open(os.path.join(trash, "files", "build.2")) as f:
            self.assertEqual(f.read(), "again")

    def test_when_the_trash_cant_take_it_it_stays(self):
        d = tempfile.mkdtemp(prefix="sl-trash-", dir=self.home)
        sl._DISK_SEEN["report"] = (time.time(), {"items": [{"kind": "cache", "path": d, "gb": 2.0}]})
        self.addCleanup(sl._DISK_SEEN.clear)
        self.box(say=True)
        with mock.patch.object(sl, "move_to_trash", lambda p: (False, "this drive has no Trash")):
            code, got = self.act({"do": "trash", "path": d})
        self.assertEqual(code, 409)
        self.assertIn("left as it is", got["error"])
        self.assertTrue(os.path.isdir(d))

    def test_stop_one_running_job_names_it_and_needs_yes(self):
        self.board(holds=[self.hold(2, id="h1", owner="codex@shop", job="gradle test", via="run", project="shop"),
                          self.hold(2, id="h2", owner="a@x", job="claimed", via="claim")])
        stopped = []
        with mock.patch.object(sl, "_glass_targets", lambda holds, tks, t: ({FAKE_PID: (None, None)}, {})), \
                mock.patch.object(sl, "_stop_tree", lambda tree: stopped.append(sorted(tree)) or list(tree)):
            self.assertEqual(self.act({"do": "stop_job", "hold": "h1"})[1]["error"], "no_screen")
            b = self.box(say=True)
            code, got = self.act({"do": "stop_job", "hold": "h1"})
            self.assertEqual(code, 200, got)
            self.assertIn('"gradle test" (project shop)', b.asked[0][0])
            code, got = self.act({"do": "stop_job", "hold": "h2"})          # claimed: not started by Studio Lock
            self.assertEqual(code, 409)
        self.assertEqual(stopped, [[FAKE_PID]])
        self.assertTrue(any("stopped codex@shop's 'gradle test'" in a.get("what", "") for a in self.lines("audit.jsonl")))

    def phone_on_asks_its_own_box(self, mine):
        with mock.patch.object(sl, "ask_on_screen", lambda *a, **k: None):  # no screen: the terminal command
            code, got = self.act({"do": "phone_on"}, mine)
        self.assertEqual((code, got["error"]), (403, "no_screen"))
        self.assertTrue(got["how"].endswith(" phone on"))
        b = self.box(say=False)
        code, got = self.act({"do": "phone_on"}, mine)                     # its own box, every time
        self.assertEqual((code, got["error"]), (403, "no"))
        self.assertIn("Turn on Phone link?", b.asked[0][0])
        self.assertIn('"red fox"', b.asked[0][0])
        self.assertFalse(sl.load_phones()["data"]["on"])
        os.remove(sl.path(sl.ScreenAsk.COOL))                             # the pause after a No
        self.box(say=True)
        code, got = self.act({"do": "phone_on"}, mine)                     # Yes, but no phone paired yet
        self.assertEqual(code, 409)
        self.assertIn("no phone is paired", got["error"])

    def test_the_rest_through_a_granted_page(self):
        self.board(queue=[waiting("a@one", "first", 300)])
        mine = self.session()
        bodies = [{"do": "setting", "name": "observe", "value": "until", "until": sl.iso(sl.now() + sl.datetime.timedelta(hours=3))},
                  {"do": "device", "op": "add", "name": "phone-a", "process": "adb"},
                  {"do": "device", "op": "down", "name": "phone-a", "why": "cable broken"},
                  {"do": "device", "op": "up", "name": "phone-a"},
                  {"do": "device", "op": "remove", "name": "phone-a"},
                  {"do": "phone", "op": "off"}]
        for body in bodies:
            self.assertEqual(self.call("/api/person", body, mine)[0], 403, body)   # an agent's page key alone
        self.box(say=True)
        self.assertEqual(self.ask(mine)[0], 200)
        name = self.call("/api/status", session=mine)[1]["waiting"][0]["name"]
        bodies.insert(1, {"do": "priority", "op": "set", "words": ["size", name, "6.5"]})
        with mock.patch.object(sl, "person_confirms", side_effect=AssertionError("no typed word")):
            for body in bodies:
                code, got = self.call("/api/person", body, mine)
                self.assertEqual(code, 200, (body, got))
        d = sl.load_priorities()["data"]
        self.assertEqual((d["settings"]["observe"], d["sizes"][name]), ("until", 6.5))
        self.assertNotIn("phone-a", sl.raw_config(sl.config_path()).get("resources", {}))
        whats = " ".join(a.get("what", "") for a in self.lines("audit.jsonl"))
        for x in ("added phone-a", "marked down: phone-a", "removed phone-a", "observe becomes until"):
            self.assertIn(x, whats)
        code, got = self.call("/api/person", {"do": "phone", "op": "on"}, mine)   # the grant never turns it on
        self.assertEqual((code, got["error"]), (403, "phone_on"))
        self.assertEqual(self.act({"do": "trash", "path": "x"}, mine)[0], 404)
        if sys.version_info < (3, 13):                                    # Phone link can't run on this Python: said
            b = self.box(say=True)                                        # at once, before any box
            code, got = self.act({"do": "phone_on"}, mine)
            self.assertEqual((code, got["error"], b.asked), (409, "unsupported", []))
            self.assertIn("needs Python 3.13 or newer", got["text"])
        else:
            self.phone_on_asks_its_own_box(mine)
        self.assertFalse(sl.load_phones()["data"]["on"])
        self.assertEqual(self.act({"do": "phone_on", "op": "on"}, mine)[0], 400)
        self.assertEqual(self.call("/api/person", {"do": "setting", "name": "observe", "value": "until",
                                                   "until": "2000-01-01T00:00:00"}, mine)[0], 400)


def roomy(**kw):
    return dict({"fixed": True, "off": False, "capacity": 10 * 10 ** 9, "used": 0}, **kw)


class RecycleBin(Click):
    """Windows' Recycle Bin: never a delete for good, and "Moved" only for an item seen in the Bin."""
    def item(self, name="build", files=2):
        d = tempfile.mkdtemp(prefix="sl-bin-", dir=self.home)
        p = os.path.join(d, name)
        os.makedirs(p)
        for i in range(files):
            with open(os.path.join(p, "f%d" % i), "w") as f:
                f.write("x" * 100)
        return p

    def never(self, p):
        raise AssertionError("Windows must not be asked")

    def recycler(self, seen, how):
        """A stand-in for Windows (_win_recycle): "bin" keeps the item, "lost" deletes it for good, "refused" was
        stopped before a delete for good, "busy" is still at it, "half" moved one file and stopped."""
        bin_ = tempfile.mkdtemp(prefix="sl-kept-", dir=self.home)

        def go(p):
            seen.append(p)
            out = {"refused": how == "refused", "moved": [], "lost": [], "code": 0, "ended": how != "busy"}
            to = os.path.join(bin_, "$RABC")
            if how == "bin":
                os.rename(p, to)
                out["moved"].append((p, to))
            elif how == "claims":                       # says it's in the Bin, but nothing is there
                shutil.rmtree(p)
                out["moved"].append((p, to))
            elif how == "lost":
                shutil.rmtree(p)
                out["lost"].append(p)
            elif how == "half":
                os.rename(os.path.join(p, "f0"), to)
                out.update(moved=[(os.path.join(p, "f0"), to)], code=-2147467260)
            return out
        return go

    def test_what_the_bin_would_not_keep_is_refused_before_windows_is_asked(self):
        p = self.item()
        size = sl._tree_facts(p)["bytes"]
        self.assertEqual(size, 200)
        for facts, words in ((roomy(fixed=False), "has no Recycle Bin"), (roomy(off=True), "turned off"),
                             (roomy(capacity=size - 1), "this drive's Recycle Bin holds"),
                             (roomy(capacity=size + 50, used=51), "delete older things in it for good")):
            ok, why = sl._trash_windows(p, facts=lambda q, f=facts: f, recycle=self.never)
            self.assertEqual((ok, words in why), (False, True), why)
            self.assertEqual(sorted(os.listdir(p)), ["f0", "f1"])
        deep = dict(sl._tree_facts(p), longest=260)
        for tree, words in ((deep, "too long"), (dict(deep, longest=200, below=180), "too long"),
                            (dict(deep, longest=90, bytes=None), "can't be read")):
            self.assertIn(words, sl.bin_refusal(p, roomy(), tree))
        self.assertIsNone(sl.bin_refusal(p, roomy(capacity=size + 50, used=50), sl._tree_facts(p)))
        self.assertIn("network folder", sl._trash_windows("\\\\server\\share\\x", facts=self.never,
                                                          recycle=self.never)[1]) if sl.IS_WIN else None

    def test_moved_is_said_only_when_the_item_is_in_the_bin(self):
        for how, ok, words in (("bin", True, None), ("claims", False, "can't find it in the Recycle Bin"),
                               ("lost", False, "can't find it in the Recycle Bin"),
                               ("refused", False, "would have deleted it for good"),
                               ("busy", False, "hasn't finished"), ("half", False, "stopped halfway")):
            p, seen = self.item(), []
            got = sl._trash_windows(p, facts=lambda q: roomy(), recycle=self.recycler(seen, how))
            self.assertEqual((got[0], len(seen)), (ok, 1), how)
            if words:
                self.assertIn(words, got[1], how)

    def test_an_item_windows_names_another_way_is_still_seen_in_the_bin(self):
        p = self.item()
        go, long_ = self.recycler([], "bin"), os.path.join(self.home, "Long Name", "build")   # RUNNER~1 written long

        def named_long(q):
            out = go(q)
            return dict(out, moved=[(long_, out["moved"][0][1])])
        with mock.patch.object(sl, "_win_names", lambda q: {os.path.normcase(q), os.path.normcase(long_)}):
            self.assertEqual(sl._trash_windows(p, lambda q: roomy(), named_long), (True, None))

    def test_the_page_never_says_moved_or_left_as_it_is_when_that_isnt_so(self):
        for how, says, never in (("lost", "can't find it in the Recycle Bin", "left as it is"),
                                 ("half", "stopped halfway", "left as it is"),
                                 ("refused", "It is left as it is.", "Moved to")):
            p = self.item()
            sl._DISK_SEEN["report"] = (time.time(), {"items": [{"kind": "build", "path": p, "gb": 1.5}]})
            self.addCleanup(sl._DISK_SEEN.clear)
            go = self.recycler([], how)
            with mock.patch.object(sl, "move_to_trash", lambda q, g=go: sl._trash_windows(q, lambda r: roomy(), g)):
                ok, text = sl.disk_trash(p)
            self.assertFalse(ok, how)
            self.assertIn(says, text)
            self.assertNotIn(never, text)
            self.assertNotIn("Moved", text)
        self.assertTrue(any("was not seen in the" in a.get("what", "") for a in self.lines("audit.jsonl")))

    def test_the_flags_say_recycle_and_never_only_ask(self):
        self.assertTrue(sl.BIN_FLAGS & 0x00080000)                      # FOFX_RECYCLEONDELETE
        self.assertTrue(sl.BIN_FLAGS & 0x4000)                          # FOF_WANTNUKEWARNING, the last net
        with open(sl.__file__.replace(".pyc", ".py"), encoding="utf-8") as f:
            self.assertNotIn("SHFileOperationW(", f.read())

    @unittest.skipUnless(sys.platform == "win32", "Windows' own Recycle Bin")
    def test_the_sink_stops_a_delete_for_good_and_reads_where_an_item_went(self):
        import ctypes
        from ctypes import wintypes
        ptr = ctypes.c_void_p
        p = self.item()
        ole = ctypes.WinDLL("ole32")
        ole.CoInitializeEx.argtypes = [ptr, wintypes.DWORD]
        ole.CoInitializeEx(None, 2)
        self.addCleanup(ole.CoUninitialize)
        code, item = sl._shell_item(p)
        self.assertGreaterEqual(code, 0)
        self.addCleanup(lambda: sl._com_call(item, 2)())
        self.assertIn(os.path.normcase(sl._shell_name(item)), sl._win_names(p))    # a short 8.3 name comes back long
        out = {"refused": False, "moved": [], "lost": []}
        sink, keep = sl._bin_sink(p, out)
        found = ptr()
        iid = sl._com_guid("04b0f1a7-9490-44bc-96e1-4296a31252e2")
        self.assertEqual(sl._com_call(sink, 0, ptr, ptr)(ctypes.byref(iid), ctypes.byref(found)), 0)
        self.assertEqual(found.value, sink)
        iid = sl._com_guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
        self.assertLess(sl._com_call(sink, 0, ptr, ptr)(ctypes.byref(iid), ctypes.byref(found)), 0)
        before, after = sl._com_call(sink, 11, wintypes.DWORD, ptr), sl._com_call(sink, 12, wintypes.DWORD, ptr,
                                                                                    ctypes.c_long, ptr)
        self.assertEqual((before(0x80, item), out["refused"]), (0, False))
        self.assertEqual((before(0, item), out["refused"]), (-2147467260, True))         # E_ABORT: no delete for good
        self.assertEqual(after(0x80, item, 0, item), 0)
        self.assertEqual(len(out["moved"]), 1)
        self.assertIn(os.path.normcase(out["moved"][0][1]), sl._win_names(p))
        self.assertLess(after(0x80, item, 0, None), 0)
        self.assertEqual(len(out["lost"]), 1)
        self.assertEqual(sl._com_call(sink, 3)(), 0)
        self.assertEqual(sl._com_call(sink, 15, ctypes.c_uint, ctypes.c_uint)(1, 2), 0)
        self.assertEqual(sl._com_call(sink, 18)(), 0)

    @unittest.skipUnless(sys.platform == "win32", "Windows' own Recycle Bin")
    def test_windows_really_moves_it_to_its_recycle_bin_or_leaves_it(self):
        p = self.item("sl-recycle-me", files=3)
        facts = sl._bin_facts(p)
        self.assertEqual(facts["fixed"], True, facts)
        self.assertGreater(facts["capacity"], 0)
        got = sl._win_recycle(p)
        self.assertTrue(got["ended"], got)
        self.assertEqual(got["lost"], [], got)
        if not got["moved"] and os.path.isdir(p):       # no Bin for this account: left whole, never deleted
            self.assertEqual(len(os.listdir(p)), 3, got)
            self.skipTest("this Windows keeps no Recycle Bin here: %r" % got)
        kept = got["moved"][-1][1]
        self.addCleanup(lambda: shutil.rmtree(kept, ignore_errors=True))
        self.assertFalse(os.path.lexists(p))
        self.assertIn("$recycle.bin", kept.lower())
        self.assertEqual(sorted(os.listdir(kept)), ["f0", "f1", "f2"])
        q = self.item("sl-recycle-me-too", files=1)
        self.assertEqual(sl.move_to_trash(q), (True, None))
        self.assertFalse(os.path.lexists(q))


class MacTrash(unittest.TestCase):
    MOUNTS = ("/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)\n"
              "/dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse)\n"
              "//me@nas/share on /Volumes/share (smbfs, nodev, nosuid, mounted by me)\n"
              "/dev/disk4s1 on /Volumes/My Disk (1) (hfs, local, nodev, nosuid, journaled)\n")

    def test_a_network_drive_is_refused(self):
        for p, local in (("/Users/me/x", True), ("/Volumes/share/x", False), ("/Volumes/My Disk (1)/x", True)):
            with mock.patch.object(sl.os.path, "realpath", lambda q: q):
                self.assertEqual(sl._mac_local(p, self.MOUNTS), local, p)

    @unittest.skipIf(sys.platform == "win32", "POSIX paths")
    def test_moved_only_when_finder_names_it_in_a_trash(self):
        d = tempfile.mkdtemp(prefix="sl-mac-")
        self.addCleanup(shutil.rmtree, d, True)
        for says, ok in (("/Users/me/.Trash/a\n", True), ("\n", False)):
            p = os.path.join(d, "a")
            with open(p, "w") as f:
                f.write("x")

            def run(argv, **kw):
                os.rename(p, os.path.join(d, "taken"))
                return mock.Mock(returncode=0, stdout=says, stderr="")
            with mock.patch.object(sl, "_mac_local", lambda q: True), mock.patch.object(sl, "run_quiet", run):
                got = sl._trash_mac(p)
            self.assertEqual(got[0], ok, got)
        with mock.patch.object(sl, "_mac_local", lambda q: False), \
                mock.patch.object(sl, "run_quiet", side_effect=AssertionError("Finder must not be asked")):
            self.assertIn("delete it for good", sl._trash_mac(d)[1])


class PageText(unittest.TestCase):
    def test_phone_link_on_asks_its_own_box_and_no_screen_shows_a_command_only_when_there_is_one(self):
        page = sl.DASHBOARD_HTML
        self.assertIn('x === "on" ? phoneOn(m)', page)
        self.assertIn('onScreen("/api/act", { do: "phone_on" }', page)
        self.assertIn("if (d.how) m.replaceChildren(", page)

    def test_every_cleanup_item_has_its_button_and_no_command_list_is_left(self):
        page = sl.DASHBOARD_HTML
        self.assertNotIn("For what you picked", page)
        for x in ('"Stop it"', '"Move to " + TRASH', '"Stop this job"', "Watch only until", "Pin size", "Add device",
                  "Phone link (B7 Launcher)"):
            self.assertIn(x, page)
        self.assertNotIn("Studio Lock stops nothing here", page)


if __name__ == "__main__":
    unittest.main()
