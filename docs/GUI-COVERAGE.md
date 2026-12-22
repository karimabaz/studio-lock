# What the person does, and where on the page (Dec 21, 2026)

Karim, Dec 19: "get rid of this whole need to use terminal for anything... Everything is GUI and easy and polished."

Every action meant for the person, where they do it on the dashboard now, and how it is confirmed. "The box" is the
Studio Lock Yes or No box on the person's own screen (a Windows message box, a macOS dialog, zenity on Linux), with
No the default, one at a time, and a one-minute pause after a No or no answer. It names two words the page shows at
that moment, so a box some other program opened doesn't match the person's page. "Granted" means the page has had
the person's Yes once since it loaded ("Let me reorder", or the first change on that page asks); a reload, another
tab or a page process that started again asks again with one click.

The commands still work in a terminal, for people and scripts that want them, each asking for a typed word as
before. The page shows a command only where no box can open (a computer with no desktop session: a headless machine,
or only SSH), and says so. Agents' rules don't change: an agent can't loosen, reorder or set the person's choices
through the page, its API or the commands.

## On the page now

| Action | Terminal command | Where on the page | Confirmed by |
|---|---|---|---|
| Reorder the line (a nudge in Auto) | `priority nudge FIRST --before SECOND`, or `dashboard --open --reorder` | Overview, the line: drag a job or use its arrows | Granted (the box) |
| A project's level | `priority set project NAME LEVEL` | Overview, under the line: Project priorities | Granted |
| A waiting job's level | `priority set job NAME LEVEL` | Overview, the line: each job's Low, Normal, High or Urgent menu | Granted |
| An owner's, a type's or some hours' level | `priority set owner|type|hours KEY LEVEL` | Overview, the line: Your rules and settings, Add rule, and each rule's menu | Granted |
| Remove a rule, a ready-by level or a pinned size | `priority clear KIND [KEY]` | Your rules and settings: Remove, or No rule | Granted |
| Ready-by level | `priority set ready-by LEVEL` | Your rules and settings | Granted |
| Auto or My order | `priority mode auto|my-order` | Overview, the line: the Auto or My order button | Granted |
| Start beside a stuck job | `priority stuck-after MINUTES|off` | Your rules and settings | Granted |
| A rule from your nudges | `priority set owner|type KEY high` (the offer's text) | Your rules and settings: Make it a rule | Granted |
| Memory guard: auto, ask or off | `guard auto|ask|off` | Your rules and settings: Memory guard | Granted |
| A paused job: resume, stop, always allow | `guard resume|stop|allow ID` | Your rules and settings: the paused job's buttons (Stop asks once more on the page) | Granted |
| Watch only | `observe on|off` | Your rules and settings: Watch only | Granted |
| Watch only until a time | `observe until WHEN` | Your rules and settings: Watch only until | Granted |
| Pin a waiting job's memory | `priority set size NAME GB` | Your rules and settings: Pin size (and Remove) | Granted |
| A device or tool: down, working, add, remove | `down`, `up`, `add`, `remove` | Your rules and settings: Devices and tools | Granted |
| Phone link on | `phone on` | Your rules and settings: Phone link | The box, each time (it opens a port) |
| Connect directly over the internet, on (the owner's switch) | (none: only the page) | Overview, Your phone | The box, each time; it also shows the first code |
| Connect directly over the internet, off | `phone direct off` | Overview, Your phone | None needed (asks for less) |
| Phone link off | `phone off` | Your rules and settings: Phone link | Granted (anyone may ask for less from the terminal) |
| Stop a program left running (cleanup) | the program's own command | Insights, Left running: Stop it (only programs Studio Lock lists as left behind; never a booked or running job's process) | The box, each time, naming the program |
| Free disk space (cleanup) | delete it yourself | Insights, Space you could get back: Move to Recycle Bin (Trash on macOS and Linux); never deleted for good: an item the trash can't keep (no Bin on the drive, too big, a network drive) is refused and left as it is, and "Moved" is said only once it was seen there. Items with their tool's own removal command (caches, worktrees, models) show that command to copy instead, and a model's manifest or the folder looked in is never moved | The box, each time, naming the item |
| Stop one running job | (none; `ticket cancel` only cancels a waiting ticket) | Overview, Running: Stop this job (jobs Studio Lock started) | The box, each time, naming the job and project |
| Narrower starts | `width on|off` | Your rules and settings | Granted |
| Notice when I'm here | `presence on|off` | Your rules and settings | Granted |
| The AIs' own estimates | `intake routing on|off` | Your rules and settings | Granted |
| The page's look, tabs and cards | (none) | Customize | Granted |
| Close the dashboard when unused | (none) | Customize | Granted |
| Give agents more room | `mode normal` (or `using` from `paused`) | The switch at the top | The box, each time |
| Ask for less | `mode using|paused` | The switch at the top | The page's own confirm (anyone may ask for less) |
| Break the glass | `break-glass` | Break the glass at the top | The box, each time |
| Restore after a lockdown | `restore` | Restore, in the red banner | The box, each time |
| The Start menu entry (Applications, applications menu) | `setup` | Your rules and settings, Setup on this computer: Add, Fix or Remove | Granted |
| The desktop icon | `setup` | Your rules and settings, Setup on this computer: Add, Fix or Remove | Granted |
| Put back a missing icon or entry | `setup` | Overview, the line at the top: Put it back, or No thanks | None needed (only adds Studio Lock's own) |
| Undo setup | `setup --undo` | Your rules and settings, Setup on this computer: Undo setup | The box, each time, naming the agent tools; it closes this computer to phones too |
| Link or unlink OpenClaw's plugin | `openclaw plugins install --link`, `enable`, `uninstall` | Your rules and settings, Setup on this computer (shown when setup made the plugin) | The box, each time, showing the commands |
| A phone's browser | `phone web` | Overview, Your phone: Open on your phone (works on any Python 3.8 or newer) | The box, each time; fresh codes follow on that Yes while the panel is open |
| Phone link (B7 Launcher) | `phone pair` | Overview, Your phone: Pair a phone (Python 3.13 or newer; an older one is told so before anything is asked) | The box, each time (the dashboard's terminal only where no box can open); fresh codes follow on that Yes while the panel is open |
| Remove a phone | `phone forget` | Overview, Your phone: Remove | None needed (asks for less) |
| Run the bench | `bench` | The "Studio Lock bench" shortcut | The box (the console's typed word only where no box can open) |
| Look at history, insights, export | `history`, `insights`, `export` | History, Insights, Export everything | None needed (read only) |

## Not on the page, and why

| Action | Terminal command | Why |
|---|---|---|
| Cancel another agent's waiting ticket | `ticket cancel ID` | It is an agent's own command for its own ticket; the person stops a running job with Stop this job, or everything with Break the glass. |
| Go back to Studio Lock 3 | `revert-check`, then swap the file (docs/UPGRADE.md) | Not safe from this page: it is served by the file being replaced, it needs your own copy of version 3, and every running job and waiting ticket has to end first. |
| First-time setup | `setup` (with `service install` and the shortcuts) | See "First run" in README: double-clicking studio_lock.py runs it where the system allows (below). |

### First-time setup without a terminal

Double-clicking studio_lock.py (or running it with no command and no terminal) asks with the Studio Lock box, then
runs the same setup as `setup --yes`, from your home folder: the agent tools' hooks and sandbox folders for this user, the
shortcuts and the desktop icon, the background service for this user only (no administrator), and opens the dashboard.

- Windows: Python's installer associates .py files with the Python launcher; double-click works (a console flashes
  while setup runs). With pythonw.exe as the handler, nothing flashes.
- macOS: a .py file opens in an editor or Python Launcher by default, depending on what is installed, so a plain
  double-click can't be relied on. Python Launcher (installed with python.org's Python) runs it; otherwise right-click,
  Open With, Python Launcher. Without it, the first run needs `python3 studio_lock.py` once in Terminal; everything
  after that is on the page and in the shortcuts.
- Linux: file managers open .py files in an editor by default and most ask before running scripts, so this depends
  on the desktop: where "Run" is offered for executable files (GNOME Files with that setting, KDE Dolphin asks), it
  works after `chmod +x` (which itself needs a terminal or the file's Properties, "Allow executing"). Otherwise the
  first run needs `python3 studio_lock.py` once.
