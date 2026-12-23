"""Starts this version of Studio Lock, called by studio_lock.py or by this folder's own path (a ticket's runner)."""
import os
import sys


def start():
    """Run the command line and end this program with its exit code."""
    from studiolock.cli import main
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:                             # whoever read this program's output has gone
        os._exit(0)


if __name__ == "__main__":
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    start()
