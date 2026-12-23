"""The computer right now: memory, the commit limit, the processor and ports. Reads only, decides nothing."""
import contextlib
import ctypes
import os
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
    return kb["MemTotal"] / 2.0 ** 20, kb["MemAvailable"] / 2.0 ** 20


def _mac_memory():
    """From the kernel itself: starting vm_stat for it takes several times as long."""
    system = ctypes.CDLL("/usr/lib/libSystem.dylib")
    total, page, count = ctypes.c_uint64(), ctypes.c_size_t(), ctypes.c_uint(38)
    pages = (ctypes.c_uint * count.value)()             # struct vm_statistics64: free, active, inactive and more
    host = system.mach_host_self()
    if system.sysctlbyname(b"hw.memsize", ctypes.byref(total), ctypes.byref(ctypes.c_size_t(8)), None, ctypes.c_size_t(0)) or \
            system.host_page_size(host, ctypes.byref(page)) or \
            system.host_statistics64(host, 4, pages, ctypes.byref(count)):
        raise OSError("the Mac doesn't say how much memory is free")
    return total.value / 2.0 ** 30, (pages[0] + pages[2]) * page.value / 2.0 ** 30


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


def output(command, seconds=10, given=""):
    """What a program of the system prints when it reads `given`. Raises OSError or SubprocessError when it can't be asked or
    fails."""
    flags = {"creationflags": windows.NO_WINDOW} if os.name == "nt" else {}
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, input=given.encode(),
                          timeout=seconds, check=True, **flags).stdout.decode("utf-8", "replace")
