"""Studio Lock with Phone link on 127.0.0.1 only, so that a test opens nothing to the network. What it starts in the background
does the same, and is written down in Studio Lock's folder, so that no test leaves a server behind."""
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studiolock import __main__, phone_server, process, store, tickets  # noqa: E402

RUNNER = [sys.executable, os.path.abspath(__file__)]
EVERYWHERE = ((socket.AF_INET, "127.0.0.1"),)
start_detached = process.start_detached


def noted(*given):
    """process.start_detached, with a note of what it started."""
    child = start_detached(*given)
    with open(store.path("background.txt"), "a") as file:
        file.write("%d %s\n" % (child.pid, process.start_time(child.pid)))
    return child


if __name__ == "__main__":
    tickets.RUNNER, phone_server.EVERYWHERE, process.start_detached = RUNNER, EVERYWHERE, noted
    __main__.start()
