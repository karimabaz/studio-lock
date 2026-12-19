# What the person does, and where on the page (Dec 19, 2026)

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
| Watch only | `observe on|off` (`observe until` stays a command) | Your rules and settings: Watch only | Granted |
| Narrower starts | `width on|off` | Your rules and settings | Granted |
| Notice when I'm here | `presence on|off` | Your rules and settings | Granted |
| The AIs' own estimates | `intake routing on|off` | Your rules and settings | Granted |
| The page's look, tabs and cards | (none) | Customize | Granted |
| Close the dashboard when unused | (none) | Customize | Granted |
| Give agents more room | `mode normal` (or `using` from `paused`) | The switch at the top | The box, each time |
| Ask for less | `mode using|paused` | The switch at the top | The page's own confirm (anyone may ask for less) |
| Break the glass | `break-glass` | Break the glass at the top | The box, each time |
| Restore after a lockdown | `restore` | Restore, in the red banner | The box, each time |
| A phone's browser | `phone web` | Overview, Your phone: Open on your phone | The box, each time |
| Phone link (B7 Launcher) | `phone pair` | Overview, Your phone: Pair a phone | The box, each time (the dashboard's terminal only where no box can open) |
| Remove a phone | `phone forget` | Overview, Your phone: Remove | None needed (asks for less) |
| Run the bench | `bench` | The "Studio Lock bench" shortcut | The box (the console's typed word only where no box can open) |
| Look at history, insights, export | `history`, `insights`, `export` | History, Insights, Export everything | None needed (read only) |

## Not on the page, and why

| Action | Terminal command | Why it stays a command for now |
|---|---|---|
| First-time setup, the background service and the shortcuts | `setup`, `service install|uninstall`, `setup --undo` | The page exists only once Studio Lock runs, and setup changes other programs' files (agent tools' hooks and settings) with a diff to read first. A double-click way to run setup that asks with the box is the next step; until then a new user runs `python studio_lock.py setup` once, on Windows, macOS and Linux alike. After that everything is on the page and in the shortcuts it makes. |
| Stop leftover programs, free disk space (cleanup) | the commands Insights shows under "For what you picked" | Studio Lock promises never to stop a program or delete a file on its own. A page button that does either would make the page able to stop programs and delete files; the page shows each program's own command to copy instead. |
| Stop one running job, cancel another agent's ticket | `ticket cancel ID`, `release` | Studio Lock never stops a job on its own; the person's way to stop everything at once is Break the glass on the page. Stopping one chosen job from the page is a later step. |
| Watch only until a time | `observe until WHEN` | On and Off are on the page; a time picker is a later step. |
| Pin a waiting job's memory size | `priority set size NAME GB` | Pinned sizes show on the page and can be removed there; setting one is a later step. |
| Mark a device down or up, add or remove one | `down`, `up`, `add`, `remove`, `detect --write` | Studio Lock finds devices by itself; these edit the shared config and are open to agents too, so they are not the person's alone. |
| Phone link on or off for paired phones | `phone on|off` | Pair a phone turns it on; Off is asking for less. Buttons for both are a later step. |
