"""The computer's graphics: which of three kinds they are, and how much memory a card has free. Reads only.

{"kind": "shared"}               a chip that uses the computer's own memory: the memory rule covers it. A part set aside for
                                 it is no card, and no limit
{"kind": "card", "free", "total", ...}      a card with memory of its own, in GB
{"kind": "unreadable"}           a card, but nobody here can say how full it is
{"kind": "none"}                 nothing was found

Only a card that can be read ever holds a job back, so in doubt it is one of the others.
"""
import contextlib
import os
import re
import shutil
import subprocess
import sys

from . import machine

WINDOWS, MAC = os.name == "nt", sys.platform == "darwin"
if WINDOWS:
    from . import windows

DRM = "/sys/class/drm"          # where Linux lists its graphics
AMD, NVIDIA, INTEL = "0x1002", "0x10de", "0x8086"
NVIDIA_SECONDS = 3              # no longer: nvidia-smi is asked under the board's lock
INTEL_BUILT_IN = "0000:00:02.0"                         # the place of Intel's built-in graphics in every computer

# NVIDIA chips without memory of their own: nvidia-smi says "[N/A]" or "Not Supported" for its size or, on Windows, gives
# the size of the part set aside. On Windows on Arm everything is such a chip unless its name says that it is a card.
SHARED_NVIDIA = re.compile(r"\bGB10\b|\bN1X?\b|RTX Spark|\bThor\b|\bOrin\b|\bXavier\b|\bTegra\b", re.I)
NO_MEMORY = ("[n/a]", "n/a", "[not supported]", "not supported")
NVIDIA_CARD = re.compile(r"GeForce|\b[RG]TX\b|Quadro|TITAN", re.I)
OTHER_CARD = re.compile(r"Radeon\s*(\(TM\)\s*)?(RX|PRO|VII|R[579])\b(?!.*Graphics$)|\bArc\S*\s+(Pro\s+)?[AB]\d{2,3}\b", re.I)


def now():
    """The graphics as they are now. Of several cards the one with the most free memory."""
    if MAC:
        return {"kind": "shared" if _apple_chip() else "unreadable"}
    nvidia = _nvidia()
    found = nvidia + (_windows(nvidia) if WINDOWS else _linux(nvidia))
    cards = [one for one in found if one["kind"] == "card"]
    kinds = [one["kind"] for one in found]
    return max(cards, key=lambda one: one["free"]) if cards else {
        "kind": "unreadable" if "unreadable" in kinds else "shared" if kinds else "none"}


def _card(free, total, **more):
    """A card with this many GB; numbers that make no sense must not become a limit."""
    return dict(more, kind="card", free=free, total=total) if 0 <= free <= total and total > 0 else {"kind": "unreadable"}


def _apple_chip():
    with contextlib.suppress(OSError, subprocess.SubprocessError):          # (also under Rosetta, which hides it)
        return machine.output(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"]).strip() == "1"
    return False


# ---------------------------------------------------------------- NVIDIA, through its own nvidia-smi

def _ask_nvidia(question):
    """The rows nvidia-smi answers with, each as a list; empty when it isn't there or fails."""
    program = windows.find_program("nvidia-smi") if WINDOWS else shutil.which("nvidia-smi")
    try:
        text = machine.output([program, question, "--format=csv,noheader,nounits"], NVIDIA_SECONDS) if program else ""
    except (OSError, subprocess.SubprocessError):
        return []
    return [[value.strip() for value in line.split(",")] for line in text.splitlines() if line.strip()]


def _nvidia():
    found = []
    for name, *memory in _ask_nvidia("--query-gpu=name,memory.free,memory.total"):
        shared = SHARED_NVIDIA.search(name) or memory[-1:] and memory[-1].lower() in NO_MEMORY or \
            WINDOWS and windows.is_arm() and not NVIDIA_CARD.search(name)
        try:
            found.append({"kind": "shared"} if shared else _card(float(memory[0]) / 1024, float(memory[1]) / 1024))
        except (ValueError, IndexError):                # "[Unknown Error]", "[GPU requires reset]"
            found.append({"kind": "unreadable"})
    return found


# ---------------------------------------------------------------- the others

def _windows(nvidia):
    """What the names of the graphics drivers tell. Windows has no small and sure way to read how full a card is."""
    names = [name for name in windows.graphics_names() if not (nvidia and "nvidia" in name.lower())]
    return [{"kind": "unreadable" if (NVIDIA_CARD.search(name) or OTHER_CARD.search(name)) and
             not SHARED_NVIDIA.search(name) else "shared"} for name in names]


def _linux(nvidia):
    try:
        names = sorted(name for name in os.listdir(DRM) if re.match(r"card\d+$", name))
    except OSError:
        return []
    found = []
    for name in names:
        device = os.path.realpath(os.path.join(DRM, name, "device"))
        vendor = _read(device, "vendor")
        if vendor == AMD:
            found.append(_amd(device))
        elif vendor == INTEL and os.path.basename(device) != INTEL_BUILT_IN or vendor == NVIDIA and not nvidia:
            found.append({"kind": "unreadable"})
        elif vendor != NVIDIA:                          # built in, or part of the processor of a small board
            found.append({"kind": "shared"})
    return found


def _amd(device):
    """Built-in graphics have no memory clock of their own (the kernel's "GPU memory clock (dGPU only)"). The size alone tells
    nothing: up to 96 GB can be set aside for them."""
    try:
        total, used = [int(_read(device, "mem_info_vram_" + name) or "") / 2.0 ** 30 for name in ("total", "used")]
    except ValueError:
        return {"kind": "unreadable"}
    with contextlib.suppress(OSError):
        folder = os.path.join(device, "hwmon")
        if any(os.path.exists(os.path.join(folder, name, "freq2_input")) for name in os.listdir(folder)):
            return _card(total - used, total, address=os.path.basename(device))
    return {"kind": "shared"}


def _read(*names):
    try:
        with open(os.path.join(*names)) as file:
            return file.read().strip()
    except OSError:
        return None


# ---------------------------------------------------------------- what each process uses

def memory_by_process(card, pids):
    """{process id: GB of this card's memory}, as far as it can be read."""
    if card.get("address"):
        return {pid: _amd_memory(pid, card["address"]) for pid in pids}
    found = {}
    for pid, *memory in _ask_nvidia("--query-compute-apps=pid,used_memory"):
        with contextlib.suppress(ValueError, IndexError):       # Windows says "[N/A]" for most
            found[int(pid)] = found.get(int(pid), 0.0) + float(memory[0]) / 1024
    return found


def _amd_memory(pid, address):
    """From the kernel's notes on each file the process has open; two that are one client of the card count once."""
    clients, folder = {}, "/proc/%d/fdinfo" % pid
    with contextlib.suppress(OSError):
        for name in os.listdir(folder):
            told = dict(re.findall(r"^(drm-[\w-]+):\s*(\S+)", _read(folder, name) or "", re.M))
            kib = told.get("drm-memory-vram") or told.get("drm-resident-vram")
            if kib and told.get("drm-pdev") == address:
                clients[told.get("drm-client-id", name)] = int(kib) / 2.0 ** 20
    return sum(clients.values())
