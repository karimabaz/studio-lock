# Where Studio Lock 4 runs

Studio Lock is one Python file with nothing to install beyond Python 3.8 or newer. This page says, for each kind of
computer, how it is tested and what is known to be different there. "CI" means the GitHub Actions workflow in
`.github/workflows/tests.yml` runs the whole test suite and `studio_lock.py selftest` on that system on every push.
"Mocked" means tests feed Studio Lock the exact output the system is documented to give, without the real machine.
"Unverified" means nobody has run it on the real hardware yet; reports are welcome.

## The table

| Platform | Processor | How it is tested | Known limits |
| --- | --- | --- | --- |
| Windows 11 (Home and Pro) | x64 | CI: `windows-latest` (Windows Server 2025), Python 3.8, 3.12 and 3.13; one job with spaces and letters from several languages in the temporary folder's name | CI runs Windows Server, not Home or Pro; see "Windows editions" below |
| Windows 11 on Arm (Home and Pro), including Snapdragon X laptops | Arm64 | CI: `windows-11-arm` with native Arm64 Python 3.13, and with x64 Python 3.13 under the system's emulation | x64 Python works but is slower; `selftest` says so and suggests the Arm64 Python from python.org |
| Windows 10 (22H2) | x64 | CI: `windows-2022` (Windows Server 2022, an older Windows build) with Python 3.11, as the closest stand-in | Microsoft ended Windows 10 support in October 2025. Studio Lock needs Windows 10 version 1709 or later (camera and microphone use is read from version 1903), so it keeps working; not run on a real Windows 10 PC |
| RTX Spark laptops and desktops (NVIDIA N1X or N1, Windows on Arm, up to 128 GB shared memory) | Arm64 | Windows on Arm itself: CI (above). The NVIDIA chip: mocked from NVIDIA's RTX Spark porting guide | Unverified on real hardware. The graphics chip is treated as shared memory, like Apple Silicon. The chip's name in nvidia-smi is not documented; on Windows on Arm, Studio Lock treats an NVIDIA chip as shared unless its name is a discrete card's (GeForce RTX or GTX with a model number, RTX with a model number, RTX PRO, RTX A, Quadro, TITAN), never by size: the RTX Spark carve-out can be about 16 GB. By name only: see "Not yet verified" |
| macOS on Apple Silicon: MacBook Air and Pro, Mac mini, Mac Studio, iMac | Arm64 (M1 and later) | CI: `macos-latest` (Apple Silicon), Python 3.13 | Intel Macs are not supported. A Mac mini or Mac Studio needs nothing different from a laptop: keep-awake uses `caffeinate -i`, which works on mains power, and presence reads the keyboard and mouse idle time, which desktops report too. The camera and microphone are not read on macOS (that needs special permission) |
| Ubuntu, Debian, Fedora, Rocky and other RHEL-family, Arch, openSUSE | x64 | CI: Ubuntu runners (Python 3.8, 3.10, 3.11, 3.13, 3.14) and five distribution containers, each with the Python it ships, run as an ordinary user | The containers have no systemd: there `service install` says so plainly and installs nothing (also checked in CI) |
| Linux on Arm (Ubuntu, Fedora) | Arm64 | CI: `ubuntu-24.04-arm` with Python 3.12, and Fedora in a container on an Arm runner | |
| DGX Spark (NVIDIA GB10, DGX OS) | Arm64 | DGX OS is Ubuntu 24.04 on Arm with Python 3.12: that combination runs in CI. The GB10 chip: mocked from NVIDIA's DGX Spark known issues and GB10 FAQ | Unverified on real hardware. nvidia-smi says "Not Supported" or "[N/A]" for the chip's memory; Studio Lock treats the chip as shared memory, so graphics jobs share it and the memory rules and the memory guard cover them |
| Fedora Silverblue, Kinoite and Bazzite (immutable Fedora) | x64 | Unverified: no test runs on them. Nothing in Studio Lock writes outside your home folder, and these systems ship Python 3 and systemd, so no difference is expected | Unverified on a real install. Inside a toolbox or distrobox, see "Containers" below |
| WSL2 | x64, Arm64 | The forwarding to Windows is tested in CI with stand-ins; a real WSL is not | With Windows Python reachable, every command goes to the Windows side, so there is one board. Without it, Studio Lock runs inside WSL on its own; WSL without systemd has no service (said plainly) |
| Containers: toolbox, distrobox, Docker, Podman, dev containers, agent sandboxes | any | CI: the distribution containers. Mocked: cgroup v1 and v2 limits | A memory or processor limit on the container, or on any group above it (a slice, a pod), is read, so Studio Lock sees the smaller computer and the room left in it. See "Machine size" below. A service set up inside a container would start outside it, so it isn't installed there (`service install` says why and exits with code 3); run `studio_lock service install` on the host. Sharing one board across containers needs a shared home and a shared process view (toolbox and distrobox share the host's) |

## Graphics

| Machine | What Studio Lock sees | How it is tested |
| --- | --- | --- |
| NVIDIA cards (GeForce, RTX, workstation) | Each card's size and use from nvidia-smi; jobs book graphics memory per card. On Windows, what a job's graphics spills past the card into the computer's memory (the "Shared Usage" counters) is shown and kept in the history; it is not added to the job's memory need, because Windows is expected to count it in the job's committed memory already, which is what Studio Lock measures there (to be confirmed: see "Graphics memory in the commit" below) | CI (mocked nvidia-smi output) |
| NVIDIA chips with shared memory (GB10, N1X, N1, Jetson) | Shared memory, like Apple Silicon: never "no graphics" | Mocked; unverified on real hardware |
| AMD cards on Linux | Each card's size and use from the amdgpu driver | Mocked |
| AMD Strix Halo (Radeon 8060S, 8050S) and other AMD built-in chips (8040S, any three-digit M model such as 890M or 780M, Vega and RX Vega, "Radeon Graphics") on Windows, with a large carve-out set in the firmware (for example 96 GB of 128) | A built-in chip that shares the computer's memory: the carve-out is used first and is no limit, so no graphics job waits because it is full. What a job's graphics needs past it is booked as the computer's memory (Windows' "Shared Usage" counters show it), and the memory rules decide. Windows reports only the rest as the computer's memory, so they work from that. `status` and `selftest` show the graphics memory in use there and the history keeps it, and the job's measured memory (its commit) is expected to count it already, so it is not added again. See "Graphics memory in the commit" below | Mocked (a Windows test with a 96 GB carve-out, and the counters faked); unverified on real hardware |
| The same chips with a small carve-out (under 4 GB, such as the firmware's Auto setting), and Intel built-in graphics (whatever size its driver reports; on Linux when it is the only graphics) | Shared memory: graphics uses the computer's memory, which the memory rules and the memory guard (including the commit limit) cover. On Windows the spill (here, all of the graphics memory) is shown and kept in the history | Mocked; unverified on real hardware |
| AMD built-in chips on Linux | A carve-out of 4 GB or more is marked as built-in when the driver says so (or, where this user may not ask it, when the processor's Radeon graphics is the only AMD graphics), and it is no limit: graphics goes on in the computer's memory. A program's memory on Linux doesn't include its graphics memory, so what doesn't fit the carve-out is booked on top, and the driver's shared pool (GTT) counts as the job's graphics memory. With a smaller carve-out the graphics is shared memory and what a job uses there isn't read | Mocked; unverified on real hardware |
| Any card on Windows | Use from Windows' own counters; a card's size from the registry when exactly one card can be matched | CI (counters only; runners have no graphics card) |
| Apple Silicon | Shared memory | CI |
| Several cards of mixed makes | NVIDIA cards and, on Linux, AMD cards are each listed; on Windows, a second card of another make beside an NVIDIA card is not listed, so jobs are only placed on the NVIDIA ones | Mocked |

On shared-memory machines a job's learned memory is what the system counts for its processes. Graphics memory a
driver holds outside them is still seen by the memory guard, which watches the system's own free memory.

## Machine size

Studio Lock sizes the computer from the process that asks: its memory and processor limits (a container's, a slice's)
and the processors it may use (taskset, a cpuset). Every agent on one computer normally runs with the same, so they
agree. When agents that share one board run with different limits (one in a limited container, one on the host), each
judges room by its own size; give them the same limits, or set the size in the config (`machine.cores`,
`machine.memory_gb`) so all of them use one.

## Graphics memory in the commit (expected, to be confirmed)

On Windows, Studio Lock measures a job's memory as its committed memory (the job object's peak). Graphics memory a
driver keeps in the computer's memory (the "Shared Usage" counters) is backed by committed memory, by the way WDDM
backs graphics allocations, so it is expected to be in that number already; Studio Lock never adds it again. Whether
a built-in chip's carve-out also lands in a job's commit is not known yet. Neither point is verified on real
hardware: every graphics job on Windows writes its peaks side by side in the history (`diag_commit_gb`, the job
object's own peak before any shared daemon's growth; `diag_daemon_growth_gb`; `diag_working_set_gb`;
`diag_gpu_dedicated_gb`, on the card it booked; `diag_gpu_shared_gb`), so real machines can show it. Any adjustment
waits for that data.

## Windows editions

Studio Lock uses only what every edition of Windows 10 (version 1709 and later) and Windows 11 has, Home and Pro
alike, and needs no administrator:

- the background service is a Scheduled Task for your own user at logon, with the lowest privileges and no stored
  password (`schtasks`, on every edition);
- keep-awake (`SetThreadExecutionState`), presence (keyboard and mouse idle time, full-screen apps, camera and
  microphone use from Windows' privacy records), job objects, and the processor, disk and graphics counters are on
  every edition;
- the registry is only ever read, never written.

Nothing uses Group Policy, Hyper-V or Windows Sandbox, which are Pro-only. A test checks that it stays that way. On a
locked-down work computer, an administrator may have turned off Scheduled Tasks or the performance counters: then the
service isn't installed (the message says why) or the graphics and disk readings are missing, and everything else
works.

## Names and paths

User names and folders in any language, and paths with spaces (OneDrive folders such as `OneDrive - Contoso`, work
profiles), are tested: one CI job on Windows and one on Linux put every test's files under a temporary folder named
with spaces and letters from several languages. On Windows, OneDrive moves Documents and Desktop but not your user
folder, where Studio Lock keeps its files (`.studio-lock`), so syncing never touches them. If you set
`STUDIO_LOCK_HOME` to a folder OneDrive syncs, Studio Lock retries when a sync or a virus scan briefly holds a
file it is replacing.

Studio Lock 3.0.0, kept as the one-line revert, prints in Windows' code page: when its output goes to a pipe (an
agent's command) and a path has letters outside that code page, it stops with an error. Studio Lock 4 never does.

On Linux and macOS, if Studio Lock's home folder has a space in its path, jobs don't share one make jobserver
(make splits its settings at spaces); they still run, each sized on its own.

Windows paths longer than 260 characters need Windows' long paths setting (an administrator turns it on once). Studio
Lock's own files sit in short paths, so this only matters for a job's own files.

## Not yet verified on real hardware

- DGX Spark and RTX Spark (both mocked from NVIDIA's documentation).
- Windows 10, and Windows 11 Home and Pro as such (CI runs Windows Server).
- Fedora Silverblue, Kinoite and Bazzite; SELinux in enforcing mode (Studio Lock reads only your own processes and
  writes only in your home folder, so no effect is expected).
- WSL2 with and without systemd.
- AMD Strix Halo and other AMD built-in graphics on Windows: the carve-out, the spill counters and the chip names are
  mocked from how Windows and AMD's drivers name them; not yet run on a real one.
- That graphics memory in the computer's memory is already in a job's commit on Windows (expected from how WDDM backs
  allocations), and whether a carve-out is too: the `diag_` fields of graphics jobs will show it.
- Windows on Arm with an external NVIDIA card: cards are told from the built-in chip by name only (GeForce RTX or GTX
  with a model number, RTX PRO, RTX A, RTX with a model number, Quadro, TITAN). Windows' own flag for a built-in
  adapter (DXCore's IsIntegrated) is a COM interface, not cheap to reach from Python without extra packages, so it is
  not read: a built-in chip that nvidia-smi named like a discrete card ("GeForce RTX 50xx") would be booked as a card
  until this is verified on hardware.
- Python 3.9 on Windows and macOS (3.9 runs in CI on Rocky Linux 9).
