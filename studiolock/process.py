"""Processes: who one is, everything a job started, its memory, pausing it, and starting a command at low priority.

A process id alone is never trusted, because the system gives it to another process later: every question and every
action here takes the id together with the time that process started. Knows nothing about bookings or files.
"""
import contextlib
import ctypes
import errno
import os
import signal
import struct
import subprocess
import sys
import time

WINDOWS, MAC = os.name == "nt", sys.platform == "darwin"
if WINDOWS:
    from . import windows
else:
    import resource

GB = 2.0 ** 30


# ---------------------------------------------------------------- who a process is

GONE = "gone"


def start_time(pid):
    """A number for when the process started, the same as long as it lives; None when it is gone or can't be looked at."""
    found = _look(pid)
    return None if found == GONE else found


def is_running(pid, started=None):
    """Does this very process still run? `started` is what start_time said of it earlier (None: any with this id). When the
    system can't tell, yes: a job that runs must never lose what it booked."""
    found = _look(pid)
    if found is None and WINDOWS:
        return windows.is_running(int(pid), started)
    return found is None or found != GONE and started in (None, found)


def is_same(pid, started):
    """Is it surely this very process? Only then may it be paused or stopped."""
    return started is not None and _look(pid) == started


def _look(pid):
    """When the process started, GONE, or None when the system can't tell."""
    try:
        pid = int(pid)
        if pid <= 0:
            return GONE
        if WINDOWS:
            return windows.start_time(pid)
        if MAC:
            return _mac_start_time(pid)
        fields = _linux_fields(pid)
        return GONE if fields[0] == "Z" else int(fields[19])        # Z: ended, only not collected yet
    except (FileNotFoundError, ProcessLookupError, TypeError):
        return GONE
    except (OSError, ValueError, IndexError):
        return None


def _linux_fields(pid):
    """The fields of /proc/PID/stat after the name, which may hold anything: state, parent, group and so on."""
    with open("/proc/%d/stat" % pid, "rb") as file:
        return file.read().rsplit(b")", 1)[1].decode("ascii").split()


def _mac_info(pid, kind, size):
    """What the Mac's own process library says of a process, as bytes; None when it isn't allowed to say. Raises
    ProcessLookupError when there is none, or it has ended and is only not collected yet."""
    info = ctypes.create_string_buffer(size)
    library = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    ctypes.set_errno(0)
    if library.proc_pidinfo(pid, kind, ctypes.c_uint64(0), info, size) == size:
        return info.raw
    if ctypes.get_errno() == errno.ESRCH:
        raise ProcessLookupError(pid)
    return None


def _mac_start_time(pid):
    info = _mac_info(pid, 3, 136)                       # struct proc_bsdinfo; its last two numbers are the start time
    if info is None:
        return None
    seconds, micro = struct.unpack_from("<QQ", info, 120)
    return seconds * 1000000 + micro


def _mac_table():
    library = ctypes.CDLL("/usr/lib/libproc.dylib")
    pids, found = (ctypes.c_int * (library.proc_listallpids(None, 0) + 100))(), {}
    for pid in pids[:library.proc_listallpids(pids, ctypes.sizeof(pids))]:
        with contextlib.suppress(ProcessLookupError):
            short = _mac_info(pid, 13, 64)              # struct proc_bsdshortinfo, of everyone's processes: id, parent
            task = _mac_info(pid, 4, 96)                # struct proc_taskinfo, only of one's own: all memory, that in use
            if short:
                found[pid] = (struct.unpack_from("<I", short, 4)[0], struct.unpack_from("<Q", task, 8)[0] / GB if task else 0.0)
    return found


# ---------------------------------------------------------------- everything a job started

def table():
    """{process id: (parent's id, memory in GB or None)} of everything that runs; empty when it can't be read."""
    try:
        if WINDOWS:
            return {pid: (parent, None) for pid, parent in windows.parents().items()}
        if MAC:
            return _mac_table()
    except OSError:
        return {}
    page, found = os.sysconf("SC_PAGE_SIZE") / GB, {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                fields = _linux_fields(int(name))
                found[int(name)] = (int(fields[1]), int(fields[21]) * page)
            except (OSError, ValueError, IndexError):
                pass                                    # it ended while the list was read
    return found


def family(pid, started, everything, group=None):
    """The process and all it started, as {id: start time}; empty when it isn't that process any more. `group` is the
    name start() gave the job: Windows keeps its processes together under it."""
    children, found, look = {}, {}, []
    for child, (parent, _) in everything.items():
        children.setdefault(parent, []).append(child)
    if pid in everything and is_running(pid, started):
        look.append((pid, started))
    while look:
        parent, parent_started = look.pop()
        found[parent] = parent_started
        for child in children.get(parent, []):
            child_started = start_time(child)           # Windows: an orphan keeps the id of a parent long gone, which
            if child not in found and child_started is not None and (       # may be another process by now
                    parent_started is None or child_started >= parent_started):
                look.append((child, child_started))
    if WINDOWS and group:
        found.update({member: start_time(member) for member in windows.job_members(group) if member not in found})
    found.pop(os.getpid(), None)
    return found


def memory_gb(pids, everything):
    """Memory these processes use together, in GB (on Windows what they were promised, like the peak there)."""
    if WINDOWS:
        return sum(windows.committed_gb(pid) for pid in pids)
    return sum(everything[pid][1] for pid in pids if pid in everything)


# ---------------------------------------------------------------- pausing and stopping

def pause(pids):
    """Hold these processes ({id: start time}) where they are. Returns the ones that are held."""
    return {pid: started for pid, started in pids.items() if is_same(pid, started) and _send(pid, "STOP")}


def resume(pids):
    """Let held processes go on; the ones that ended meanwhile are left out."""
    for pid, started in pids.items():
        if is_running(pid, started):
            _send(pid, "CONT")


def stop(pids, patience=5.0):
    """End these processes and see them gone: asked first, ended for good after `patience` seconds (Windows has no way to
    ask). Only the person's Break the glass does this."""
    for what, seconds in (("KILL", 5.0),) if WINDOWS else (("TERM", patience), ("KILL", 5.0)):
        left = [pid for pid, started in pids.items() if is_same(pid, started)]
        for pid in left:
            _send(pid, what)
        until = time.monotonic() + seconds
        while time.monotonic() < until and any(is_same(pid, pids[pid]) for pid in left):
            time.sleep(0.05)


def _send(pid, what):
    try:
        if WINDOWS:
            act = {"STOP": windows.suspend, "CONT": windows.resume, "KILL": windows.terminate}.get(what)
            return bool(act and act(pid))
        os.kill(pid, getattr(signal, "SIG" + what))
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- starting

class HeldBack(Exception):
    """The command was not started, because `before` refused."""


class Child:
    """A command started at low priority, with its memory measured. Its input and output are this process's own, or
    `output` (a file descriptor) and no input. `before(pid, started)` hears of its process before that does anything; if it
    raises, the command never runs. Raises OSError or ValueError when it can't be started, HeldBack when `before` raised."""

    def __init__(self, command, group, env, output=None, before=lambda pid, started: None):
        self._job, streams = None, {}
        if output is not None:
            streams = {"stdin": subprocess.DEVNULL, "stdout": output, "stderr": output}
        if WINDOWS:
            self._popen = subprocess.Popen(windows.command_line(command), env=env,
                                           creationflags=windows.SUSPENDED | windows.BELOW_NORMAL, **streams)
            self._job = windows.job_object(group, int(self._popen._handle))
            try:                                        # until it runs it ends with this program
                before(self._popen.pid, start_time(self._popen.pid))
            except Exception as error:
                self._popen.kill()
                raise HeldBack(str(error))
            if not windows.resume(self._popen.pid):
                self._popen.kill()
                raise OSError("Windows would not let it run")
            windows.let_outlive(self._job)
        else:
            def first():                                # in the new process itself, which then becomes the command: so this
                os.nice(5)                              # happens even if the program that started it is killed now
                before(os.getpid(), start_time(os.getpid()))
            try:
                self._popen = subprocess.Popen(command, env=env, preexec_fn=first, **streams)
            except subprocess.SubprocessError as error:
                raise HeldBack(str(error))
        self.pid, self.started = self._popen.pid, start_time(self._popen.pid)

    def wait(self):
        """The command's exit code, once it has ended. Ctrl+C reached the command too: it decides, this waits."""
        while True:
            with contextlib.suppress(KeyboardInterrupt):
                code = self._popen.wait()
                return 128 - code if code < 0 else code          # ended by a signal: 128 and its number, as shells say

    def pass_on(self, number):
        """Hand a signal this process got to the command."""
        resume({self.pid: self.started})
        if is_same(self.pid, self.started):
            with contextlib.suppress(OSError):
                os.kill(self.pid, number)

    def peak_gb(self):
        """The most memory it used, as the system counted it; None when it didn't. Call once, after wait()."""
        if self._job:
            peak = windows.job_peak_gb(self._job)
            windows.kernel32.CloseHandle(self._job)
            return peak
        if WINDOWS:
            return None
        return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (GB if MAC else 2.0 ** 20)


def start_detached(command, folder, env, output, around=()):
    """Start a program that outlives this one and its terminal, with its output going to `output` (None: nowhere). `around`:
    the groups of the jobs this one runs in; the new program is in none of them."""
    output = subprocess.DEVNULL if output is None else output
    streams = {"stdin": subprocess.DEVNULL, "stdout": output, "stderr": output, "cwd": folder, "env": env}
    if not WINDOWS:
        return subprocess.Popen(command, start_new_session=True, **streams)
    alone = windows.NO_WINDOW | windows.NEW_GROUP
    for _ in range(10 if around else 1):                # (another one that starts now may have just closed the way out)
        with contextlib.suppress(OSError), windows.way_out(around):     # out of the job object of an agent's shell too
            return subprocess.Popen(command, creationflags=alone | windows.BREAKAWAY, **streams)
        time.sleep(0.01)
    return subprocess.Popen(command, creationflags=alone, **streams)    # that shell doesn't let go of what it starts


def ends_with_its_shell():
    """Windows: will this process be ended when the program that started it closes?"""
    return WINDOWS and windows.ends_with_its_shell()
