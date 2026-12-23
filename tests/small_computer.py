"""Studio Lock on a pretend computer with little memory: the real program, real jobs and real memory, but the total is what
PRETEND_GB says, and free is that less what the jobs really use. So a burst that would bring a computer to a halt can be
tried on one that has room for it. Every reading's free memory goes to pretend_free.txt in Studio Lock's folder."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studiolock import __main__, board, machine, process, rules, tickets, turns  # noqa: E402


def memory():
    total, everything = float(os.environ["PRETEND_GB"]), process.table()
    used = sum(process.memory_gb(turns.processes(hold, everything), everything) for hold in board.load()["holds"])
    with open(os.path.join(os.environ["STUDIO_LOCK_HOME"], "pretend_free.txt"), "a") as file:
        file.write("%.2f\n" % (total - used))
    return dict(machine.NOTHING, total=total, free=total - used)


machine.memory = memory
tickets.RUNNER = [sys.executable, os.path.abspath(__file__)]
if os.environ.get("NO_LAST_RESORT"):
    rules.last_resort = lambda *seen: None
if __name__ == "__main__":
    __main__.start()
