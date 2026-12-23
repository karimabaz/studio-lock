"""Starts this version of Studio Lock, called by studio_lock.py or by this folder's own path (a ticket's runner)."""
import os
import sys


def start(place=""):
    """Run the command line and end this program with its exit code. `place`: "studio_pc" for the B7 studio PC's words."""
    from studiolock.cli import main
    words = sys.argv[1:]
    try:
        if place == "studio_pc":
            from studiolock import studio_pc
            studio_pc.set_places()
            words = studio_pc.translate(words)
        code = main(words)
        sys.exit(code - 2 ** 32 if code >= 2 ** 31 else code)       # Windows: a crash's code is too big for sys.exit as it is
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:                             # whoever read this program's output has gone
        os._exit(0)


if __name__ == "__main__":
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    start()
