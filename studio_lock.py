#!/usr/bin/env python3
"""Studio Lock: several AI agents share one computer without clashing over it or bringing it to a halt.

This is only the door: the file every project calls. versions/current.txt beside it names the version to start (its folder
in versions/); without that file it is the one in this folder. So a new version is put in place, or an older one put back,
by changing one small file, and jobs that run finish with the version they started with.
"""
import os
import re
import runpy
import sys


def current():
    """(the folder that holds the version to start, the words and places it uses: "" or "studio_pc")."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "versions", "current.txt"), encoding="utf-8") as file:
            name, place = (file.read(200).split() + ["", ""])[:2]
    except FileNotFoundError:
        return here, ""
    folder = os.path.join(here, "versions", name)
    if not re.match(r"[A-Za-z0-9][A-Za-z0-9.-]*$", name) or not os.path.isdir(folder):
        sys.exit("studio_lock: versions/current.txt names no version that is there. Tell the person")
    return folder, place


if __name__ == "__main__":
    version, words = current()
    if os.path.isdir(os.path.join(version, "studiolock")):
        sys.path.insert(0, version)
        from studiolock.__main__ import start
        start(words)
    elif version == os.path.dirname(os.path.abspath(__file__)):         # else the door would open itself without end
        sys.exit("studio_lock: no version is chosen here. Tell the person")
    else:                                               # a version from before this one was a single file
        runpy.run_path(os.path.join(version, "studio_lock.py"), run_name="__main__")
