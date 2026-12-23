"""Processes: who one is, everything a job started, its memory, pausing it, and starting a command at low priority.

A process id alone is never trusted, because the system gives it to another process later: every question and every
action here takes the id together with the time that process started. Knows nothing about bookings or files.
"""
import contextlib
import ctypes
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

def start_time(pid):
    """A number for when the process started, the same as long as it lives; None when there is no such process."""
    try:
        if WINDOWS:
            return windows.start_time(int(pid))
        if MAC:
            return _mac_start_time(int(pid))
        fields = _linux_fields(int(pid))
        return None if fields[0] == "Z" else int(fields[19])        # ended, only not collected yet
    except (OSError, ValueError, TypeError, IndexError):
        return None


def is_running(pid, started=None):
    """Does this very process still run? `started` is what start_time said of it earlier (None: any with this id)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    now = start_time(pid)
    if now is not None:
        return started is None or now == started
    if WINDOWS:
        return windows.is_running(pid, started)
    if not MAC:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _linux_fields(pid):
    """The fields of /proc/PID/stat after the name, which may hold anything: state, parent, group and so on."""
    with open("/proc/%d/stat" % pid, "rb") as file:
        return file.read().rsplit(b")", 1)[1].decode("ascii").split()


def _mac_start_time(pid):
    """Microseconds, from the system's own process library."""
    info = ctypes.create_string_buffer(136)             # struct proc_bsdinfo; its last two numbers are the start time
    if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(pid, 3, ctypes.c_uint64(0), info, 136) != 136:
        return None
    seconds, micro = struct.unpack_from("<QQ", info.raw, 120)
    return seconds * 1000000 + micro


# ---------------------------------------------------------------- everything a job started

def table():
    """{process id: (parent's id, memory in GB or None)} of everything that runs; empty when it can't be read."""
    try:
        if WINDOWS:
            return {pid: (parent, None) for pid, parent in windows.parents().items()}
        if MAC:
            out = subprocess.run(["/bin/ps", "-Ao", "pid=,ppid=,rss="], stdout=subprocess.PIPE,
                                 stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).stdout
            rows = [line.split() for line in out.decode("ascii", "replace").splitlines()]
            return {int(pid): (int(parent), int(kb) / 2.0 ** 20) for pid, parent, kb in rows}
    except (OSError, ValueError, subprocess.SubprocessError):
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
    return {pid: started for pid, started in pids.items() if is_running(pid, started) and _send(pid, "STOP")}


def resume(pids):
    """Let held processes go on; the ones that ended meanwhile are left out."""
    for pid, started in pids.items():
        if is_running(pid, started):
            _send(pid, "CONT")


def stop(pids, patience=5.0):
    """End these processes: asked first, ended for good after `patience` seconds. Only the person's Break the glass
    does this."""
    left = {pid: started for pid, started in pids.items() if is_running(pid, started)}
    for pid in left:
        _send(pid, "TERM")
    until = time.monotonic() + (0 if WINDOWS else patience)
    while left and time.monotonic() < until:
        time.sleep(0.1)
        left = {pid: started for pid, started in left.items() if is_running(pid, started)}
    for pid in left:
        _send(pid, "KILL")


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

class Child:
    """A command started at low priority, with its memory measured. Its input and output are this process's own, or
    `output` (a file descriptor) and no input. Raises OSError or ValueError when it can't be started."""

    def __init__(self, command, group, env, output=None):
        self._job, streams = None, {}
        if output is not None:
            streams = {"stdin": subprocess.DEVNULL, "stdout": output, "stderr": output}
        if WINDOWS:
            self._popen = subprocess.Popen(windows.command_line(command), env=env,
                                           creationflags=windows.SUSPENDED | windows.BELOW_NORMAL, **streams)
            self._job = windows.job_object(group, int(self._popen._handle))
            if not windows.resume(self._popen.pid):
                self._popen.kill()
                raise OSError("Windows would not let it run")
        else:
            self._popen = subprocess.Popen(command, env=env, preexec_fn=_below_normal, **streams)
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
        if is_running(self.pid, self.started):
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


def _below_normal():
    os.nice(5)


def start_detached(command, folder, env, output):
    """Start a program that outlives this one and its terminal, with its output going to `output` (None: nowhere)."""
    output = subprocess.DEVNULL if output is None else output
    streams = {"stdin": subprocess.DEVNULL, "stdout": output, "stderr": output, "cwd": folder, "env": env}
    if not WINDOWS:
        return subprocess.Popen(command, start_new_session=True, **streams)
    alone = windows.NO_WINDOW | windows.NEW_GROUP
    try:                                                # out of the job object an agent's shell may be in
        return subprocess.Popen(command, creationflags=alone | windows.BREAKAWAY, **streams)
    except OSError:                                     # that shell doesn't let go of what it starts
        return subprocess.Popen(command, creationflags=alone, **streams)


def ends_with_its_shell():
    """Windows: will this process be ended when the program that started it closes?"""
    return WINDOWS and windows.ends_with_its_shell()
