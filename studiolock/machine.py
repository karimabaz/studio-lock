"""The computer right now: memory, the commit limit, the processor and a graphics card. Reads only, decides nothing."""
import contextlib
import os
import re
import shutil
import socket
import subprocess
import sys

if os.name == "nt":
    from . import windows

NOTHING = {"total": None, "free": None, "limit": None, "committed": None}


def memory():
    """{total, free, limit, committed} in GB. limit and committed: Windows' promise of memory, None elsewhere. All None
    when memory can't be read."""
    try:
        if os.name == "nt":
            return dict(zip(("total", "free", "limit", "committed"), windows.memory()))
        total, free = _mac_memory() if sys.platform == "darwin" else _linux_memory()
        return dict(NOTHING, total=total, free=free)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        return dict(NOTHING)


def _linux_memory():
    kb = {}
    with open("/proc/meminfo") as file:
        for line in file:
            name, value = line.split(":", 1)
            kb[name] = int(value.split()[0])
    total, free = kb["MemTotal"] / 2.0 ** 20, kb["MemAvailable"] / 2.0 ** 20
    limit, used = _container_memory()                   # a container with a memory limit is a smaller computer
    return (total, free) if limit is None else (min(total, limit), min(free, max(0.0, limit - used)))


def _container_memory():
    """(limit, used without cached files) in GB of the control group this runs in, or (None, None) without a limit."""
    try:
        with open("/proc/self/cgroup") as file:
            group = next(line[3:].strip() for line in file if line.startswith("0::"))
        folder = "/sys/fs/cgroup" + group.rstrip("/")
        with open(folder + "/memory.max") as file:
            limit = int(file.read())
        with open(folder + "/memory.current") as file:
            used = int(file.read())
        with open(folder + "/memory.stat") as file:
            cached = next(int(line.split()[1]) for line in file if line.startswith("inactive_file "))
        return limit / 2.0 ** 30, (used - cached) / 2.0 ** 30
    except (OSError, ValueError, StopIteration):
        return None, None


def _mac_memory():
    total = int(_output(["/usr/sbin/sysctl", "-n", "hw.memsize"])) / 2.0 ** 30
    text = _output(["/usr/bin/vm_stat"])
    page = int(re.search(r"page size of (\d+)", text).group(1))
    pages = sum(int(re.search(r"Pages %s:\s+(\d+)" % kind, text).group(1)) for kind in
                ("free", "inactive", "speculative"))
    return total, pages * page / 2.0 ** 30


def processor_times():
    """(idle, all): two readings tell how busy the processor was between them. None where the system doesn't say."""
    try:
        if os.name == "nt":
            return windows.processor_times()
        with open("/proc/stat") as file:
            times = [int(value) for value in file.readline().split()[1:]]
        return times[3] + times[4], sum(times)
    except (OSError, ValueError, IndexError):
        return None


def processor_percent(before, after):
    """How busy the processor was between two processor_times(); on a Mac, from its load over the last minute."""
    if before and after and after[1] > before[1]:
        return max(0.0, 100.0 * (1 - (after[0] - before[0]) / (after[1] - before[1])))
    if sys.platform == "darwin":
        return min(100.0, 100.0 * os.getloadavg()[0] / (os.cpu_count() or 1))
    return None


def port_in_use(port):
    """Does any program on this computer listen on this port?"""
    if os.name == "nt":                                 # there a connection takes seconds to be refused, so the port is
        with contextlib.closing(socket.socket()) as probe:      # taken for a moment instead
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", port))
                return False
            except OSError:
                return True
    for address in ("127.0.0.1", "::1"):
        try:
            socket.create_connection((address, port), 0.2).close()
            return True
        except OSError:
            pass
    return False


def card():
    """{free, total} in GB of the graphics card with memory of its own that has the most free, or None. Read through
    nvidia-smi: a chip that shares the computer's memory needs no reading, the memory rule covers it."""
    program = _nvidia_smi()
    if not program:
        return None
    try:
        rows = [line.split(",") for line in _output([program, "--query-gpu=memory.free,memory.total",
                                                     "--format=csv,noheader,nounits"]).splitlines()]
        cards = [{"free": float(free) / 1024, "total": float(total) / 1024} for free, total in rows]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return max(cards, key=lambda one: one["free"]) if cards else None


def card_memory_by_process():
    """{process id: GB of graphics memory} on such a card."""
    program, found = _nvidia_smi(), {}
    if program:
        try:
            for line in _output([program, "--query-compute-apps=pid,used_memory",
                                 "--format=csv,noheader,nounits"]).splitlines():
                pid, mb = line.split(",")
                found[int(pid)] = found.get(int(pid), 0.0) + float(mb) / 1024
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}
    return found


def _nvidia_smi():
    return windows.find_program("nvidia-smi") if os.name == "nt" else shutil.which("nvidia-smi")


def _output(command):
    flags = {"creationflags": windows.NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                          timeout=10, check=True, **flags).stdout.decode("utf-8", "replace")
