#!/usr/bin/env python3
"""Put this version of Studio Lock in a folder, and choose which version the folder's studio_lock.py starts.

  python rollout/put_in_place.py FOLDER               copy this version to FOLDER/versions. Changes nothing that runs
  python rollout/put_in_place.py FOLDER --door NAME   keep the studio_lock.py that is there as versions/NAME and put the door
                                                      in its place. NAME goes on being what starts
  python rollout/put_in_place.py FOLDER --use 4.0.0-beta.3   start this version from now on (--place studio_pc: with its words)

--use writes one small file in one step: that puts a version in place, and `--use NAME` puts the one before back. Jobs that
run finish with the version they started with.
"""
import argparse
import os
import re
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from studiolock import __version__  # noqa: E402

DOOR = os.path.join(ROOT, "studio_lock.py")


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("folder")
    what = options.add_mutually_exclusive_group()
    what.add_argument("--door", metavar="NAME")
    what.add_argument("--use", metavar="VERSION")
    options.add_argument("--place", default="", choices=["", "studio_pc"])
    options = options.parse_args()
    if not re.match(r"[A-Za-z0-9][A-Za-z0-9.-]*$", options.door or options.use or "x"):
        sys.exit("a version's name has letters, numbers, dots and dashes only")
    if options.door:
        put_door(options.folder, options.door)
    elif options.use:
        use(options.folder, options.use, options.place)
    else:
        copy_version(options.folder)


def copy_version(folder):
    place = os.path.join(folder, "versions", __version__)
    if os.path.exists(place):
        sys.exit("version %s is there already; a version never changes once it is in place" % __version__)
    part = place + ".part"                              # whole or not at all, should this be cut short
    shutil.rmtree(part, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "studiolock"), os.path.join(part, "studiolock"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    replace(part, place)
    print("copied to %s. Nothing that runs has changed" % place)


def put_door(folder, name):
    door, kept = os.path.join(folder, "studio_lock.py"), os.path.join(folder, "versions", name)
    if is_door(door):
        sys.exit("the door is there already")
    if os.path.exists(kept):
        sys.exit("there is a version %s already: choose another name" % name)
    if os.path.exists(door):
        os.makedirs(kept)
        shutil.copyfile(door, os.path.join(kept, "studio_lock.py"))
        write(os.path.join(folder, "versions", "current.txt"), name + "\n")     # only the door reads it
    shutil.copyfile(DOOR, door + ".part")
    replace(door + ".part", door)
    print("the door is in place%s" % (", and starts %s, the file that was there" % name if os.path.exists(kept) else ""))


def use(folder, name, place):
    if not is_door(os.path.join(folder, "studio_lock.py")):
        sys.exit("nothing changed: the studio_lock.py in %s is not the door, so it wouldn't look at versions. First: --door "
                 "NAME" % folder)
    version = os.path.join(folder, "versions", name)
    if not any(os.path.exists(os.path.join(version, one)) for one in ("studiolock", "studio_lock.py")):
        sys.exit("nothing changed: there is no version %s in %s" % (name, os.path.join(folder, "versions")))
    write(os.path.join(folder, "versions", "current.txt"), "%s\n%s\n" % (name, place))
    print("%s starts from now on" % name)


def is_door(file_path):
    """Is this file the door, whatever its line endings (a sync may have changed them)?"""
    try:
        with open(file_path, encoding="utf-8-sig") as there, open(DOOR, encoding="utf-8-sig") as door:
            return there.read() == door.read()
    except (OSError, ValueError):
        return False


def write(file_path, text):
    with open(file_path + ".part", "w", encoding="utf-8", newline="\n") as file:
        file.write(text)
    replace(file_path + ".part", file_path)


def replace(part, place):
    """In one step. Windows refuses while a program reads the old one, which takes an instant."""
    for attempt in range(100):
        try:
            return os.replace(part, place)
        except PermissionError:
            if attempt == 99:
                raise
            time.sleep(0.05)


if __name__ == "__main__":
    main()
