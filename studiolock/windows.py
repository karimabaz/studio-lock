"""What Studio Lock asks of Windows itself, each call typed once. Imported only on Windows; knows nothing about jobs."""
import contextlib
import ctypes
import msvcrt
import ntpath
import os
import re
import shutil
import time
import winreg
from ctypes import wintypes

GB = 2.0 ** 30
SUSPENDED, BELOW_NORMAL = 0x00000004, 0x00004000        # how a job's first process is created
NO_WINDOW, NEW_GROUP, BREAKAWAY = 0x08000000, 0x00000200, 0x01000000
QUERY, SUSPEND_RESUME, TERMINATE = 0x1000, 0x0800, 0x0001
CLOCK_MARGIN = 300 * 10 ** 7                             # 5 minutes, as start_time() counts: the clock may be set after a restart
STILL_ACTIVE, ACCESS_DENIED, NO_SUCH_PROCESS, MORE_DATA = 259, 5, 87, 234
KILL_ON_CLOSE, MAY_BREAK_AWAY = 0x2000, 0x1800          # limits of a job object
PRIORITY_CLASS, BREAKAWAY_OK = 0x20, 0x800

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")


class MemoryStatus(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [(name, ctypes.c_ulonglong) for name in (
        "total", "free", "commit_limit", "commit_free", "total_virtual", "free_virtual", "free_extended")]


class ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", ctypes.c_long), ("flags", wintypes.DWORD),
                ("name", ctypes.c_wchar * 260)]


class ProcessMemory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "peak_working_set", "working_set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "committed",
        "peak_committed")]


class BasicLimits(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong), ("flags", wintypes.DWORD),
                ("min_working_set", ctypes.c_size_t), ("max_working_set", ctypes.c_size_t),
                ("processes", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                ("scheduling", wintypes.DWORD)]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", BasicLimits), ("io", ctypes.c_ulonglong * 6)] + [(name, ctypes.c_size_t) for name in (
        "process_memory", "job_memory", "peak_process", "peak_job")]


def _type(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, list(arguments)


_type(kernel32, "OpenProcess", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
_type(kernel32, "GetTickCount64", ctypes.c_ulonglong)
_type(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
_type(kernel32, "GetExitCodeProcess", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
_type(kernel32, "GetProcessTimes", wintypes.BOOL, wintypes.HANDLE, *[ctypes.POINTER(ctypes.c_ulonglong)] * 4)
_type(kernel32, "TerminateProcess", wintypes.BOOL, wintypes.HANDLE, wintypes.UINT)
_type(kernel32, "K32GetProcessMemoryInfo", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(ProcessMemory),
      wintypes.DWORD)
_type(kernel32, "CreateToolhelp32Snapshot", wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD)
_type(kernel32, "Process32FirstW", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
_type(kernel32, "Process32NextW", wintypes.BOOL, wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
_type(kernel32, "GlobalMemoryStatusEx", wintypes.BOOL, ctypes.POINTER(MemoryStatus))
_type(kernel32, "GetSystemTimes", wintypes.BOOL, *[ctypes.POINTER(ctypes.c_ulonglong)] * 3)
_type(kernel32, "CreateJobObjectW", wintypes.HANDLE, ctypes.c_void_p, wintypes.LPCWSTR)
_type(kernel32, "OpenJobObjectW", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
_type(kernel32, "AssignProcessToJobObject", wintypes.BOOL, wintypes.HANDLE, wintypes.HANDLE)
_type(kernel32, "SetInformationJobObject", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
      wintypes.DWORD)
_type(kernel32, "QueryInformationJobObject", wintypes.BOOL, wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
      wintypes.DWORD, ctypes.c_void_p)
_type(kernel32, "CreateFileW", wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
_type(ntdll, "NtSuspendProcess", ctypes.c_long, wintypes.HANDLE)
_type(ntdll, "NtResumeProcess", ctypes.c_long, wintypes.HANDLE)


@contextlib.contextmanager
def _process(pid, access=QUERY):
    """An open handle on a process, or None when there is none to open; closed afterwards."""
    handle = kernel32.OpenProcess(access, False, pid)
    try:
        yield handle
    finally:
        if handle:
            kernel32.CloseHandle(handle)


# ---------------------------------------------------------------- processes

def is_running(pid, started=None):
    """Does the process with this id, `started` then, still run? False only when Windows says so. One that may not be opened
    exists, but it is another one when `started` is well before the computer started: the system has that id now."""
    with _process(pid) as handle:
        if not handle:
            error = ctypes.get_last_error()
            if error == ACCESS_DENIED and started is not None:
                return started >= _computer_started() - CLOCK_MARGIN
            return error != NO_SUCH_PROCESS
        code = wintypes.DWORD()
        return not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == STILL_ACTIVE


def _computer_started():
    """When this start-up of the computer began, counted as start_time() counts."""
    return int((time.time() + 11644473600) * 10 ** 7) - kernel32.GetTickCount64() * 10 ** 4


def start_time(pid):
    """When the process was created (a number that never repeats for the same id), or None. None too for one that has ended:
    Windows still knows it while any program holds a handle on it."""
    with _process(pid) as handle:
        created, ended, kernel, user = [ctypes.c_ulonglong() for _ in range(4)]
        if not handle or not kernel32.GetProcessTimes(handle, *map(ctypes.byref, (created, ended, kernel, user))):
            return None
        return None if ended.value else created.value


def committed_gb(pid):
    """Memory the process was promised, in GB: the unit a job object's peak has too. 0 when it can't be read."""
    with _process(pid) as handle:
        memory = ProcessMemory(size=ctypes.sizeof(ProcessMemory))
        if not handle or not kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(memory), memory.size):
            return 0.0
        return memory.committed / GB


def parents():
    """{process id: parent's id} of everything that runs."""
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return {}
    try:
        entry, found = ProcessEntry(size=ctypes.sizeof(ProcessEntry)), {}
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found[entry.pid] = entry.parent
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return found
    finally:
        kernel32.CloseHandle(snapshot)


def suspend(pid):
    with _process(pid, SUSPEND_RESUME) as handle:
        return bool(handle) and ntdll.NtSuspendProcess(handle) == 0


def resume(pid):
    with _process(pid, SUSPEND_RESUME) as handle:
        return bool(handle) and ntdll.NtResumeProcess(handle) == 0


def terminate(pid):
    with _process(pid, TERMINATE) as handle:
        return bool(handle) and bool(kernel32.TerminateProcess(handle, 1))


# ---------------------------------------------------------------- job objects: a job's processes as one

def job_object(name, process_handle):
    """A job object with this name, holding everything in it below normal priority, with the process put in. What it starts
    stays inside (way_out() is for the few that may not): Git Bash leaves a job object that lets it, and what it starts then
    belongs to nobody that can be found.
    Until let_outlive() it all ends when this program does. None when Windows refuses (it then runs outside one)."""
    job = kernel32.CreateJobObjectW(None, name)
    if not job:
        return None
    if not _limit(job, KILL_ON_CLOSE) or not kernel32.AssignProcessToJobObject(job, process_handle):
        kernel32.CloseHandle(job)
        return None
    return job


def let_outlive(job):
    """From now on what is in the job object goes on when this program ends."""
    if job:
        _limit(job)


@contextlib.contextmanager
def way_out(names):
    """While this lasts, what is started with BREAKAWAY leaves the job objects with these names."""
    around = [job for job in (kernel32.OpenJobObjectW(0x0002, False, name) for name in names) if job]
    try:
        for job in around:
            _limit(job, BREAKAWAY_OK)
        yield
    finally:
        for job in around:
            _limit(job)
            kernel32.CloseHandle(job)


def _limit(job, more=0):
    limits = ExtendedLimits(basic=BasicLimits(flags=PRIORITY_CLASS | more, priority=BELOW_NORMAL))
    return kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))


def job_peak_gb(job):
    """The most memory the job object's processes were promised together, or None."""
    limits = ExtendedLimits()
    if not kernel32.QueryInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits), None):
        return None
    return limits.peak_job / GB


def job_members(name):
    """The ids of the processes in the job object with this name; empty when there is no such job object."""
    job = kernel32.OpenJobObjectW(0x0004, False, name)
    if not job:
        return set()
    try:
        room = 1024
        while True:
            class Ids(ctypes.Structure):
                _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * room)]
            ids = Ids()
            if kernel32.QueryInformationJobObject(job, 3, ctypes.byref(ids), ctypes.sizeof(ids), None):
                return {int(pid) for pid in ids.ids[:ids.listed]}
            if ctypes.get_last_error() != MORE_DATA or room >= 65536:
                return set()
            room *= 8
    finally:
        kernel32.CloseHandle(job)


def ends_with_its_shell():
    """Is this process in a job object that ends it when the program that started it closes?"""
    limits = ExtendedLimits()
    if not kernel32.QueryInformationJobObject(None, 9, ctypes.byref(limits), ctypes.sizeof(limits), None):
        return False
    return bool(limits.basic.flags & KILL_ON_CLOSE) and not limits.basic.flags & MAY_BREAK_AWAY


# ---------------------------------------------------------------- the computer

def memory():
    """(total, free, commit limit, committed) in GB, or None."""
    status = MemoryStatus(length=ctypes.sizeof(MemoryStatus))
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return (status.total / GB, status.free / GB, status.commit_limit / GB,
            (status.commit_limit - status.commit_free) / GB)


def processor_times():
    """(idle, all) processor time since the computer started, or None."""
    idle, kernel, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
    if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    return idle.value, kernel.value + user.value        # kernel time includes the idle time


def graphics_names():
    """The names of the graphics drivers in use, or that were."""
    names, drivers = [], r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    for number in range(32):
        with contextlib.suppress(OSError):
            names.append(str(_registry(r"%s\%04d" % (drivers, number), "DriverDesc")))
    return names


def is_arm():
    """Is the processor itself an Arm one? A Python made for the other kind isn't told so in its environment."""
    try:
        return _registry(r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment", "PROCESSOR_ARCHITECTURE") == "ARM64"
    except OSError:
        return False


def _registry(key, name):
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as opened:
        return winreg.QueryValueEx(opened, name)[0]


def open_append(path):
    """A file descriptor that can only add to the end of the file, whoever else writes it, and never opens a link."""
    handle = kernel32.CreateFileW(path, 0x0004 | 0x0080 | 0x00100000, 0x7, None, 4, 0x80 | 0x00200000, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        code = ctypes.get_last_error()
        raise OSError(0, ctypes.FormatError(code).strip(), path, code)
    return msvcrt.open_osfhandle(handle, os.O_APPEND | os.O_WRONLY)


# ---------------------------------------------------------------- starting a command
# Windows starts only .exe files by itself. npm, npx, yarn and gradlew are batch files, which run through cmd.exe, and
# cmd.exe reads its line once more: every word is quoted for the program and then escaped for cmd.exe, the way
# cross-spawn does it for Node.js. What no escaping carries safely (a double quote or a line break) is refused.

_SPECIAL = re.compile(r'([()\][%!^"`<>&|;, *?])')
_SHIM = re.compile(r"node_modules[\\/]\.bin[\\/][^\\/]+\.cmd$", re.I)


def find_program(name):
    """The file Windows would start for this name, or None: never one from the current folder unless the name says so."""
    if "/" in name or "\\" in name:
        return shutil.which(name)
    endings = (".com", ".exe", ".bat", ".cmd")
    endings = ("",) if name.lower().endswith(endings) else endings
    here = os.path.normcase(os.path.realpath(os.getcwd()))
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if os.path.isabs(folder) and os.path.normcase(os.path.realpath(folder)) != here:
            for ending in endings:
                if os.path.isfile(os.path.join(folder, name + ending)):
                    return os.path.join(folder, name + ending)
    return None


def command_line(command):
    """What to hand to Windows for this command: a list, or for a batch file the whole line for cmd.exe. Raises
    ValueError for one that can't be given to a batch file safely."""
    program = find_program(command[0])
    if not program or not program.lower().endswith((".bat", ".cmd")):
        return [program or command[0]] + command[1:]
    if any(character in word for word in command[1:] for character in '"\r\n\0'):
        raise ValueError("%s is a batch file, and a double quote or a line break can't be given to one safely" %
                         ntpath.basename(program))
    twice = bool(_SHIM.search(program))                 # it hands its words to cmd.exe a second time
    words = [_SPECIAL.sub(r"^\1", ntpath.normpath(program))] + [_escaped(word, twice) for word in command[1:]]
    return '"%s" /d /v:off /s /c "%s"' % (os.environ.get("COMSPEC", "cmd.exe").replace('"', ""), " ".join(words))


def _escaped(word, twice):
    quoted = '"%s"' % re.sub(r"(\\*)$", lambda slashes: slashes.group(1) * 2, word, count=1)
    once = _SPECIAL.sub(r"^\1", quoted)
    return _SPECIAL.sub(r"^\1", once) if twice else once
