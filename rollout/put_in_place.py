#!/usr/bin/env python3
"""Put this version of Studio Lock in a folder beside the others, and choose which version the folder starts.

  python rollout/put_in_place.py FOLDER                 copy this version to FOLDER/versions, and the door if it isn't there
  python rollout/put_in_place.py FOLDER --use 5.0.0     start this version from now on (--place studio_pc: with its words)
  python rollout/put_in_place.py FOLDER --add NAME FILE keep an older one-file version as versions/NAME

Copying changes nothing that runs. --use writes one small file in one step: that is how a version is put in place, and
how the one before is put back. Jobs that run finish with the version they started with.
"""
import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from studiolock import __version__  # noqa: E402


def write(file_path, text):
    part = "%s.new.%d" % (file_path, os.getpid())
    with open(part, "w", encoding="utf-8", newline="\n") as file:
        file.write(text)
    os.replace(part, file_path)


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("folder")
    options.add_argument("--use", metavar="VERSION")
    options.add_argument("--place", default="", choices=["", "studio_pc"])
    options.add_argument("--add", nargs=2, metavar=("NAME", "FILE"))
    options = options.parse_args()
    versions = os.path.join(options.folder, "versions")
    if options.use:
        if not os.path.isdir(os.path.join(versions, options.use)):
            sys.exit("there is no version %s in %s" % (options.use, versions))
        write(os.path.join(versions, "current.txt"), "%s\n%s\n" % (options.use, options.place))
        print("%s starts from now on" % options.use)
        return
    if options.add:
        name, file_path = options.add
        os.makedirs(os.path.join(versions, name), exist_ok=True)
        shutil.copyfile(file_path, os.path.join(versions, name, "studio_lock.py"))
        print("kept as versions/%s" % name)
        return
    place = os.path.join(versions, __version__, "studiolock")
    if os.path.exists(place):
        sys.exit("version %s is there already; a version never changes once it is in place" % __version__)
    shutil.copytree(os.path.join(ROOT, "studiolock"), place, ignore=shutil.ignore_patterns("__pycache__"))
    if not os.path.exists(os.path.join(versions, "current.txt")):
        print("nothing chosen yet: until --use, the file that is there now goes on")
    print("copied to %s" % place)


if __name__ == "__main__":
    main()
