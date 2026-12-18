# Moving from Studio Lock 3 to the version 4 beta, and back

Studio Lock 3 is the stable version. This page moves one computer from Studio Lock 3 to Studio Lock 4.0.0 beta 1 and,
if you want, back again. Both are one file with the same name, in the same folder, using the same board, so the move is
a file swap plus a few checks. Your agents don't need new instructions.

The commands use the usual folders: `~/studio-lock` on Mac and Linux, `C:\StudioLock` on Windows. If yours is
elsewhere, change the paths. On Mac and Linux the commands are for a terminal; on Windows they are for PowerShell (on
Windows, if `python` isn't found, try `py`).

## What stays and what changes

- **The file.** Version 4 replaces `studio_lock.py` in place. Hooks, scripts and agent instructions that name that path
  keep working.
- **The board and the history.** Both versions use the same folder: `~/.studio-lock` on Mac and Linux,
  `%USERPROFILE%\.studio-lock` on Windows (or `STUDIO_LOCK_HOME` if you set it). Version 4 reads Studio Lock 3's
  `board.json`, `history.jsonl`, `config.json` and `mode.json` where they are and deletes none of them. It keeps the
  board in a form Studio Lock 3 still reads, and only adds fields Studio Lock 3 ignores.
- **New files.** Version 4 adds its own files beside those, and a private folder for your own settings next to it:
  `~/.studio-lock-private` on Mac and Linux, `%USERPROFILE%\.studio-lock-private` on Windows. Studio Lock 3 never reads
  them.
- **Your agents' commands.** The `run`, `claim`, `release`, `status`, `down` and `up` commands from Studio Lock 3's
  rules still work on version 4, and busy is still exit code 75. The busy reasons are worded differently: version 4
  names the measured numbers.
- **Your switch.** "I'm using it" and "Pause new jobs" are written where Studio Lock 3 reads them too.

## Before you start

- Python 3.8 or newer (Phone link for B7 Launcher needs 3.13 or newer; everything else runs on 3.8).
- On a Mac, Apple silicon (M1 or later). Intel Macs aren't supported by version 4.
- Pick a quiet moment if you can. It is safe while jobs run (see "What your agents see during the switch"), but a quiet
  computer makes the first look easier to read.

## Step 1: keep a copy of Studio Lock 3

Mac and Linux:

```
mkdir -p ~/studio-lock-v3-backup
cp ~/studio-lock/studio_lock.py ~/studio-lock-v3-backup/studio_lock.py
cp -R ~/.studio-lock ~/studio-lock-v3-backup/home-copy
```

Windows:

```
New-Item -ItemType Directory -Force C:\StudioLock-v3-backup | Out-Null
Copy-Item C:\StudioLock\studio_lock.py C:\StudioLock-v3-backup\studio_lock.py
Copy-Item -Recurse "$HOME\.studio-lock" C:\StudioLock-v3-backup\home-copy
```

The copy of `.studio-lock` is only a safety net. Going back doesn't need it.

## Step 2: turn on version 4's rules (this beta only)

In this beta, version 4's new rules for who starts when (the memory floor with nothing set aside, the memory guard's
pausing, the planner and the AI Intake Form's routing) apply only to the agents named in the environment variable
`STUDIO_LOCK_V4_OWNERS`. Everyone else gets Studio Lock 3's rules from the version 4 file. To give every agent version
4's rules, set it to `*` for your user:

Mac (zsh, the default shell):

```
echo 'export STUDIO_LOCK_V4_OWNERS="*"' >> ~/.zshrc
```

Linux (bash):

```
echo 'export STUDIO_LOCK_V4_OWNERS="*"' >> ~/.bashrc
```

Windows:

```
[Environment]::SetEnvironmentVariable("STUDIO_LOCK_V4_OWNERS", "*", "User")
```

Then close and reopen your terminal and restart your agent tools. Check from a new terminal, and from inside each agent
(ask it to run the same line): `echo $STUDIO_LOCK_V4_OWNERS` on Mac and Linux, `$env:STUDIO_LOCK_V4_OWNERS` in
PowerShell. It should print `*`. An app you start from the Dock or a desktop menu may not read your shell's settings
on Mac and Linux; if it prints nothing there, start that app from a terminal.

## Step 3: swap in version 4

Download into a new name first, then move it over the old file in one step, so no agent ever reads a half-written file.

Mac and Linux:

```
curl -fL -o ~/studio-lock/studio_lock.py.new https://raw.githubusercontent.com/karimabaz/studio-lock/v4.0.0-beta.1/studio_lock.py
mv ~/studio-lock/studio_lock.py.new ~/studio-lock/studio_lock.py
```

Windows:

```
Invoke-WebRequest -Uri https://raw.githubusercontent.com/karimabaz/studio-lock/v4.0.0-beta.1/studio_lock.py -OutFile C:\StudioLock\studio_lock.py.new
Move-Item -Force C:\StudioLock\studio_lock.py.new C:\StudioLock\studio_lock.py
```

Or download `studio_lock.py` from the [release page](https://github.com/karimabaz/studio-lock/releases/tag/v4.0.0-beta.1)
and do the same two steps by hand.

## Step 4: check it

Mac and Linux (on Windows, `python C:\StudioLock\studio_lock.py` in place of `python3 ~/studio-lock/studio_lock.py`):

```
python3 ~/studio-lock/studio_lock.py --version
python3 ~/studio-lock/studio_lock.py status
python3 ~/studio-lock/studio_lock.py selftest
```

The version starts with `4.0.0`. `status` shows what runs and waits, including jobs Studio Lock 3 started. Keep the
`selftest` output for your report.

## Step 5 (optional): setup

`setup` tells the agent tools on this computer about Studio Lock (a skill, instructions, hooks that never block),
installs the background service for your login only (no administrator), and adds a "Studio Lock" shortcut. It shows
every change first and prints how to undo it. Run it from your home folder, not from the folder that holds
`studio_lock.py`, and after step 2, so the background service gets the setting too.

Mac and Linux:

```
cd ~
python3 ~/studio-lock/studio_lock.py setup --dry-run
python3 ~/studio-lock/studio_lock.py setup
```

Windows:

```
cd $HOME
python C:\StudioLock\studio_lock.py setup --dry-run
python C:\StudioLock\studio_lock.py setup
```

The Studio Lock 3 rules you already gave your agents can stay; they keep working. [SETUP.md](SETUP.md) says what setup
writes for each tool.

## What your agents see during the switch

- **A job a Studio Lock 3 command already started** keeps running. That command finishes it and releases its booking
  on Studio Lock 3's code, and version 4 shows it running until then.
- **A Studio Lock 3 command already waiting** (`--wait`) keeps waiting on Studio Lock 3's code, and starts its job when
  there is room. Studio Lock 3 never reloads its file.
- **The next command any agent runs** is version 4. It accepts Studio Lock 3's command lines.
- **A Studio Lock 3 dashboard** that is already open keeps running Studio Lock 3 until you close it. Close it and open
  version 4's: `python3 ~/studio-lock/studio_lock.py dashboard --open`.

## Going back to Studio Lock 3

### 1. Ask version 4 what to finish first

```
python3 ~/studio-lock/studio_lock.py revert-check
```

It prints "nothing to do before swapping back to Studio Lock 3" (exit code 0), or a list, each with its command: the
background service (`service uninstall`), a job the memory guard paused (`guard resume ID`; Studio Lock 3 can't resume
it), a break-the-glass lockdown (`restore`; Studio Lock 3 would stay paused), and queued tickets still waiting or
running. Do those, then run `revert-check` again.

### 2. Undo setup, while version 4 is still the file

Only if you ran setup. It takes out only Studio Lock's own text from each file, the background service and the
shortcuts, and leaves everything else as it was:

```
python3 ~/studio-lock/studio_lock.py setup --undo
```

### 3. Put Studio Lock 3 back

From your copy, Mac and Linux:

```
cp ~/studio-lock-v3-backup/studio_lock.py ~/studio-lock/studio_lock.py.new
mv ~/studio-lock/studio_lock.py.new ~/studio-lock/studio_lock.py
```

Windows:

```
Copy-Item C:\StudioLock-v3-backup\studio_lock.py C:\StudioLock\studio_lock.py.new
Move-Item -Force C:\StudioLock\studio_lock.py.new C:\StudioLock\studio_lock.py
```

No copy? Studio Lock 3.0.0, exactly as it is on the main branch today, is at
`https://raw.githubusercontent.com/karimabaz/studio-lock/c72f99baae0a7effcd713e5f0c93a449b3ca6c1f/studio_lock.py`.
Download it into `studio_lock.py.new` the same way as in step 3.

### 4. Turn off version 4's rules

Mac: delete the `STUDIO_LOCK_V4_OWNERS` line from `~/.zshrc`. Linux: delete it from `~/.bashrc`. For example:

```
sed -i.bak '/STUDIO_LOCK_V4_OWNERS/d' ~/.zshrc      Mac
sed -i '/STUDIO_LOCK_V4_OWNERS/d' ~/.bashrc         Linux
```

Windows:

```
[Environment]::SetEnvironmentVariable("STUDIO_LOCK_V4_OWNERS", $null, "User")
```

Studio Lock 3 doesn't read it, so this only matters if you try version 4 again later.

### 5. Check it

```
python3 ~/studio-lock/studio_lock.py --version
python3 ~/studio-lock/studio_lock.py status
python3 ~/studio-lock/studio_lock.py selftest
```

The version is `3.0.0`.

### What your agents see when you go back

- **A job version 4 started** keeps running and is released by version 4's code when it ends. Studio Lock 3 shows it
  running until then.
- **A version 4 command waiting with `--wait`** carries on under Studio Lock 3 if its command line is one Studio Lock 3
  understands; otherwise it finishes on version 4's code, which it already loaded.
- **Waiting jobs version 4 recorded** may show in Studio Lock 3's `status` as waiting. Each one drops off after 75
  minutes unless its agent asks again.
- **The background service**, if you didn't remove it, stops by itself within seconds once the file is Studio Lock 3,
  and at each login it exits at once.
- **A version 4 dashboard page** that is open keeps showing version 4 until you close it. Studio Lock 3 has its own
  `dashboard`.
- **Your switch.** Studio Lock 3 reads the same "I'm using it" or "Pause new jobs" you set on version 4.

### What version 4 leaves behind

Studio Lock 3 uses `board.json`, `history.jsonl`, `config.json` and `mode.json` in `~/.studio-lock` (on Windows,
`%USERPROFILE%\.studio-lock`). Everything else there, and the private folder `~/.studio-lock-private`
(`%USERPROFILE%\.studio-lock-private` on Windows), is version 4's. Studio Lock 3 ignores it all. Keep it if you might
try version 4 again (it keeps what version 4 learned about your jobs), or delete the private folder and those extra
files if you want nothing left.

## Trying version 4 again later

Do steps 2 to 4 again. Then look at the mode in `status`. Version 4 keeps its own copy of your switch and obeys the
stricter of its copy and Studio Lock 3's, so if you set "I'm using it" on version 4 and switched back to normal on
Studio Lock 3, version 4 may still say `using` until that time runs out. To end it now, run this from your own
terminal (not from an agent; only you may loosen the switch):

```
python3 ~/studio-lock/studio_lock.py mode normal
```

## Tell us what you saw

[Open an issue](https://github.com/karimabaz/studio-lock/issues/new) with your system, chip, memory size, Python
version, which agents you ran, the `selftest` output, and what happened, in either direction. Studio Lock never sends
anything anywhere, so read anything you paste first and share only what you're comfortable sharing.
