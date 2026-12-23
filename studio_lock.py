#!/usr/bin/env python3
"""Studio Lock: several AI agents share one computer without clashing over it or bringing it to a halt.

This is only the door: the file every project calls. It starts the version named in versions/current.txt beside it, or the
one in this folder when there is none, so a new version is put in place, or taken back, by changing that one small file.
"""
import os
import re
import sys


def package_folder():
    """The folder that holds the version to start."""
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "versions", "current.txt"), encoding="utf-8") as file:
            name = file.read(100).strip()
    except FileNotFoundError:
        return here
    if not re.match(r"[A-Za-z0-9][A-Za-z0-9.-]*$", name):
        sys.exit("studio_lock: versions/current.txt doesn't name a version")
    return os.path.join(here, "versions", name)


if __name__ == "__main__":
    sys.path[0] = package_folder()
    from studiolock.__main__ import start
    start()
