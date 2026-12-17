#!/usr/bin/env python3
"""Make the B7 kit's shared file (kit/studio_lock.py) from Studio Lock 4: studio_lock.py exactly as it is, with the
kit block (kit_front.py) put just above its last lines, and those last lines run through the kit block.

  python rollout/kit/make_kit_file.py [--v4 studio_lock.py] [--out kit_studio_lock.py] [--owners "B7 BASE"]

--owners sets who gets Studio Lock 4's new rules: "B7 BASE" (BASE first, the default) or "*" (every chat).
Standard library only. Writes only the --out file."""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
TAIL = ('if __name__ == "__main__":\n    lean_start(sys.argv[1:])\n    restartable(sys.argv[1:])\n'
        '    sys.exit(main_quiet_pipe())\n')
KIT_TAIL = 'if __name__ == "__main__":\n    sys.exit(kit_main(sys.argv[1:]))\n'
OWNERS_LINE = 'KIT_V4_OWNERS = "B7 BASE"'


def build(v4_text, front_text, owners="B7 BASE"):
    """The kit file's text. Refuses (ValueError) a Studio Lock file whose last lines aren't the expected ones."""
    nl = "\r\n" if "\r\n" in v4_text else "\n"         # a Windows checkout may have CRLF line endings
    v4_text, front_text = v4_text.replace("\r\n", "\n"), front_text.replace("\r\n", "\n")
    if not v4_text.endswith(TAIL) or "def v4_owner(" not in v4_text:
        raise ValueError("this studio_lock.py doesn't end the way Studio Lock 4 does; the kit block can't go in")
    if OWNERS_LINE not in front_text or '"' in owners or "\n" in owners:
        raise ValueError("the kit block or the owners value isn't the expected one")
    front = front_text.replace(OWNERS_LINE, 'KIT_V4_OWNERS = "%s"' % owners, 1)
    return (v4_text[:-len(TAIL)] + front.rstrip("\n") + "\n\n\n" + KIT_TAIL).replace("\n", nl)


def main(argv=None):
    ap = argparse.ArgumentParser(description="make the B7 kit's studio_lock.py from Studio Lock 4")
    ap.add_argument("--v4", default=os.path.join(ROOT, "studio_lock.py"))
    ap.add_argument("--front", default=os.path.join(HERE, "kit_front.py"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--owners", default="B7 BASE")
    a = ap.parse_args(argv)
    with open(a.v4, encoding="utf-8", newline="") as f:
        v4 = f.read()
    with open(a.front, encoding="utf-8", newline="") as f:
        front = f.read()
    text = build(v4, front, a.owners)
    compile(text, a.out, "exec")
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    print("wrote %s (Studio Lock 4 with the kit block; new rules for: %s)" % (a.out, a.owners))
    return 0


if __name__ == "__main__":
    sys.exit(main())
