# Security

## Reporting a problem

Please report a security problem privately: use "Report a vulnerability" on this repository's Security tab on GitHub.
If that isn't available, open an issue that says only that you have a security report (no details), and we will
reach you privately. Every report is credited in the changelog unless you ask us not to.

## What Studio Lock promises

- **No open ports and nothing sent anywhere without your permission.** The dashboard listens on 127.0.0.1 only. For a
  phone's browser ("Open on your phone"), Studio Lock opens a second listener only on this computer's own private
  overlay network address (Tailscale), only after you paired a phone or clicked the button, and every request there
  needs a paired phone's key. Turn on Phone link to see Studio Lock in B7 Launcher: encrypted, on your own network,
  and only with phones you pair. With neither, the only thing that listens is the dashboard, on 127.0.0.1. Both answer
  private networks only, unless you turn on the override, "Connect directly over the internet (owner's switch)": see
  "The owner's switch" below for what that exposes.
- **No accounts, no cloud, no telemetry.** Studio Lock never starts a network connection, with one exception: only
  while the owner's switch is on, it asks your own router, on your local network, to let your phone in. It has no B7 server to talk to and no relay, and looks nothing up on the internet.
- **It never stops a job on its own**, and it never reads or stores agent tokens, API keys or model traffic. When a job
  doesn't say which model and effort it runs on, Studio Lock looks in the agent tool's own settings file (Codex's
  config.toml, Claude Code's settings.json, Antigravity CLI's settings.json) and keeps only those two fields; it never
  opens a sign-in file. Job names
  and commands it keeps are redacted (tokens, passwords and keys become `***`), and everything it shows on the
  dashboard or sends to a phone is redacted the same way.
- **Your files are yours.** Its folders and files are readable by your user only (folders 0700, files 0600 on macOS
  and Linux; your own profile folder on Windows). That includes job-names.key, the random key that tags a job name whose secret
  was hidden (so two such jobs stay apart): on Windows it is protected like person.key, by your profile folder's own
  permissions, with no extra access list.

## Who may do what

Agents run as the same user as you, so nothing on the computer can be truly secret from them. Studio Lock makes
everything that gives agents more room, or opens the computer to a phone, something an agent can't do through any
normal command or by accident:

- In a terminal, loosening (`mode normal`, priorities, settings, `break-glass`, `restore`, `service install`, Phone
  link `pair` and `on`) asks for a word that Studio Lock shows on your own terminal and reads back from that terminal
  itself. It is refused inside an agent, when standard input isn't a terminal, and when the command isn't the
  terminal's foreground job.
- On the dashboard, the same changes need your Yes in a Studio Lock box on your own screen (a Windows message box, a
  macOS dialog, zenity on Linux), with No as the default, one box at a time, and a one-minute pause after a No or no
  answer. Each box names two words the asking page shows, so a box another program opened doesn't match your page.
  The page's key alone never does any of it. Two kinds:
  - **One Yes for the page (a grant):** reordering the line; priorities (project, job, owner, type, hours, ready-by,
    pinned sizes, Auto or My order, starting beside a stuck job, rules from your nudges, "Same project as..."); your
    Studio Lock settings, including turning the memory guard off and watch only (on, off or until a time), narrower
    starts, presence and the AIs' own estimates; jobs the memory guard paused (resume, always allow, stop); devices
    and tools; Phone link off; the Start menu entry and the desktop icon; and the page's own settings. The grant is that one page
    load's, until it closes or reloads; a new page, a reload or a page process that started again asks again. With
    no desktop session at all, only the reorder console in your own terminal can grant it.
  - **Its own box every time, whatever the page may already do:** giving agents more room with the switch, Break the
    glass, Restore, "Open on your phone" and "Pair a phone", turning Phone link on (it opens a port), turning on the
    direct connection over the internet (the owner's switch), stopping a
    program left running, moving an item to the Recycle Bin or Trash, stopping a running job, undoing setup, and linking
    or unlinking OpenClaw's plugin (which runs OpenClaw's own commands, shown in the box, and accepts nothing more). The switch's Undo may put back the looser mode that was on
    before its own switch only within a minute, and only while the mode files still hold exactly what that switch
    wrote.
  On Linux the box goes to your local, active desktop session as systemd-logind reports it (its X display, or its
  Wayland socket in your runtime folder), never to a display named in your systemd user environment, which any
  program of yours could set to a hidden screen of its own. Only where logind names no session does Studio Lock use a
  process's own display, and then only for a process running in a terminal (the reorder console, or a dashboard
  started with `--foreground`) that is not inside an agent (the same check as the terminal commands).
- "Open on your phone" (a pairing code for a phone's browser) needs your Yes in its own Studio Lock box every time
  (a Yes you gave the page for reordering doesn't count), or a page you proved by typing its words at the reorder
  console, or `studio_lock phone web` in your own terminal (refused inside an agent).
- **One Yes covers one pairing, for as long as its panel is open.** The page that asked gets a fresh code shortly before
  the old one ends. That takes the page load's own session and that pairing's own key, which only that page's memory
  holds: a program that can read the page's address and key can't start a pairing, keep one going or see a code. It ends
  when the panel closes, the page goes away, a phone pairs or Phone link is turned off.
- **Nothing is ever deleted for good.** On Windows, Studio Lock refuses what the Recycle Bin wouldn't keep before asking
  Windows (no Bin on the drive, a network drive, a Bin that is off, no room, paths too long), asks only for the Recycle
  Bin, cancels the move if Windows reports it would delete for good, and says "Moved" only after seeing the item in the
  Bin.
- Asking for less (`mode using` or `paused`, Phone link `off`, `phone forget`, removing a phone, the owner's switch off)
  is open to anyone, and so is putting back Studio Lock's own missing shortcut from the page (a fixed file in a fixed
  place; it never replaces something else). Taking one out still needs a page you granted.
- Your settings (priorities.json) and Phone link's state (phones.json) are signed with person.key, a random key
  readable only by your user. A file edited by hand or by an agent's file tool is ignored, and `status` or
  `phone list` says so.

The limit: a program running as you that sets out to get around this (one that reads person.key, or types into a
terminal it drives itself) could. This keeps honest agents honest and makes every change visible in the audit log
(audit.jsonl in the private folder); it is not a wall against hostile software running as you. The same goes for the
Studio Lock box: a program that drives your mouse could click Yes.

## Agents in a sandbox

An agent tool's sandbox (Codex's, Claude Code's optional Bash sandbox) limits where the agent's shell commands may
write. It is not a security boundary: Claude Code's own sandboxing page says so ("Bash sandboxing isn't a security
boundary"), and its file tools (Read, Edit, Write), its hooks, its MCP servers and any command it retries outside the
sandbox all run with your full access. So Studio Lock treats a sandbox as a guard against mistakes, as SECURITY.md
treats everything else, and adds what it can:

- `studio_lock setup` adds only Studio Lock's shared folder (the board, tickets, history) to the sandboxes' writable
  folders. The person's own files live in a private folder beside it (`~/.studio-lock-private`; on Windows, in your
  own profile when the board sits directly on a drive): person.key, the signed settings and Phone link state, the
  lockdown, the mode, the audit log, the person's config and catalog, the service's settings and the compiled copy of
  studio_lock.py that the service runs. It is made for you alone (0700; on Windows a protected access list for you,
  SYSTEM and Administrators), and Studio Lock refuses to use it if it is a link, someone else's, or writable by others.
- For Claude Code, setup also adds a `permissions.deny` rule (`Edit(//<private folder>/**)`, which covers Edit, Write
  and NotebookEdit) and `sandbox.filesystem.denyWrite` for the private folder.
- What agents may write can only make things stricter: the shared mode.json and the shared config.json count only
  where they ask for less (a smaller budget, a larger share for you, a sheet that must be free); a catalog.json in the
  shared folder isn't read; the service takes its settings only from the private folder and keeps its guard's pace in
  its own memory.
- Setup adds nothing to a sandbox while an older Studio Lock 4 build could still run (it read the person's files from
  the shared folder), or while studio_lock.py or its Python sits in a git work tree or an agent's workspace.

Sandboxes usually still let commands read files, person.key included; a program that sets out to misuse that key is
the limit above. Studio Lock never runs an agent's command outside that agent's own shell. One exception to be plain
about: under WSL, Studio Lock's booking command may hand itself to the Windows side through WSL interop (so WSL and
Windows agents share one board); that Windows process books and releases only, and the job itself still runs in the
agent's own WSL shell (turn it off with `STUDIO_LOCK_WSL_FORWARD=0`). Details: [docs/SETUP.md](docs/SETUP.md).

## Dashboard integrations

Studio Lock runs no integration code. Dashboards read it: `report`, the two report files the background service
keeps fresh in Studio Lock's own folder (report.json and report.prom, at a fixed place nobody can redirect, replaced
in one go so a link planted there is never followed, private to your user), and the dashboard's `/api/report` and
`/metrics` (with the page's key). All of them carry the same redacted report. Sending the report somewhere else is
the person's own scheduled task, outside Studio Lock (INTEGRATE.md).

## The dashboard

It listens only on 127.0.0.1 (a paired phone's browser gets the same page on a separate listener; see above), refuses any other host name (DNS rebinding), needs a fresh random key on every request,
checks the origin before any change, and sends a strict content security policy. By itself the page can only ask for
less; for more room it asks you in a Studio Lock box on your own screen.
"Pair a phone", Break the glass and Restore on the page each ask with a Studio Lock box on your own screen (or, where no
box can open, at a terminal); the code to scan appears only after Yes. Your priority rules, settings and paused jobs
change from the page only on a page you granted with that box, exactly as the terminal commands change them.

## A phone's browser (no app)

"Open on your phone" shows the same dashboard in a phone's browser. In short:

- **Only a private overlay network, unless you turn on the override (the owner's switch, below).** Studio Lock looks for this computer's own Tailscale address (an address in
  `fd7a:115c:a1e0::/48`, or in `100.64.0.0/10` only when the computer shows Tailscale's interface or IPv6 address and
  that address is the source of the route to Tailscale's own resolver, 100.100.100.100, and not also the default
  route's source, so a carrier's or hotspot's 100.x address is never used; found from the system's own address list
  and route lookups, with no admin rights, no `tailscale` command and no packet sent). It listens on that address
  only (port 47824, at most 32 connections at once), never on 0.0.0.0, `::`, a home network or Wi-Fi address,
  loopback or a public address; the code refuses any other address before binding, and refuses requests whose source
  isn't in Tailscale's ranges, is one of this computer's own addresses (a program on this computer), or whose Host
  isn't that address (DNS rebinding). With no such address it opens nothing,
  and the button explains Tailscale's one-time setup instead of offering an unencrypted link. Tailscale (WireGuard)
  encrypts the way between phone and computer; the page itself is plain HTTP inside that tunnel.
- **Only while wanted.** The listener opens when a pairing code is open or a phone is paired, and closes when neither
  is true. It is run by the dashboard page, the background service and `phone web`, whichever binds first.
- **Pairing.** The code needs your yes (above): the page that asked shows two words, and the Studio Lock box on your
  screen names the same two words, so a box another program opened doesn't match your page. The code goes only to the
  page that asked, in that one answer, and sits after
  the link's `#`, which a browser never sends to any server or log. It is 8 bytes of id and a 32-byte secret derived
  from person.key, works once, expires after 5 minutes, and a newer code replaces an older one (the page
  shows the next one by itself while its panel is open). A phone that scans a
  used code is told so; the computer's page shows "Paired: NAME, just now" with a Remove button.
- **Keys.** The phone's lasting key is derived from person.key (HMAC-SHA256 with its own label), so no secret is
  stored on the computer; the phone keeps it in that browser's local storage (no cookies). phones.json lists paired
  browsers and is signed with person.key, read on every request: a phone removed on the dashboard, with `studio_lock
  phone forget`, or from the phone itself is refused from its next request on.
- **Every request needs the key**, except the page file itself (the same file as in this repository, with no key, no
  setting and no data in it) and the pairing trade (at most 20 tries a minute per listener). There is no `/metrics`,
  `/api/report` or history export on that listener.
- **What a phone can do:** see the dashboard, reorder the line (pairing needed your yes, so a paired phone counts as
  you for the order), and ask for less ("I'm using it", "Pause new jobs"). It can't give agents more room, can't use
  Undo (it would give room back), can't break the glass and can't change the computer's page settings.
- **Away from home:** works wherever your own Tailscale reaches, with no port forwarding and no B7 relay. The computer has to be
  on with the service or a dashboard page running.

## The owner's switch: a direct connection over the internet

It is your computer, so you can lift the private-network limit: "Connect directly over the internet (owner's switch)",
under Your phone. It is off by default. We advise using something like Tailscale instead, because a direct connection from your phone's
browser isn't encrypted. Phone link (B7 Launcher) stays encrypted either way.

**What it exposes while it is on**

- Anyone on the internet who finds the address and port can try to connect.
- In a phone's browser the page travels as plain HTTP, over the internet and on your own local network alike. The networks
  between your phone and your computer (a cafe's Wi-Fi, the mobile provider, the internet providers, anyone on your
  own Wi-Fi) can read what the page shows, copy that phone's key, or change the page on its way.
- Someone with a copied key **sees** what that phone sees: project and job names, which agents and models run, times, waits,
  failures, recommendations and history, this computer's name, size and load. Folder paths and your user name on this computer
  are taken out on this connection as far as Studio Lock can recognize them, however they are written. It can't recognize
  everything: a project named after its folder keeps its name, a user name that is an ordinary word ("dev", "admin") goes
  only as part of a path, and a name in ordinary text ("Jane's build") stays.
- Someone with a copied key **can** reorder the line, switch to "I'm using it" or "Pause new jobs" (your agents then wait until
  you switch back at the computer), and remove that phone. They can't start a look at your disk, give agents more
  room, break the glass, change settings, pair another phone, run anything or read files.
- A copied key works until you remove that phone or turn the switch off. Turning it off ends every key that was paired over
  this connection, for good; phones paired over Tailscale stay paired.
- Your home's public address is in the QR code and the link.

**What stays**

- A phone still needs your Yes to pair, a code that works once and for minutes, and its own key on every request. There
  is never an open page without a key.
- Before that key is checked nothing says what the program or its version is: a visitor gets a plain page that names
  nothing, errors without a server name, and no hint whether a code was close. A wrong code costs one look at a file and
  is never written down.
- From outside, only the exact public address and port are accepted as the Host and the Origin, never a name, and a guessed
  home address gets the same answer as any other wrong one. A program on this computer is refused, as before, unless
  your router sends its request back in as if it came from outside; it still has no key and no code.
- Strangers have shares, so they can't use up a phone's. For the browser page: 2 new connections a second for one address (30
  at once), 4 times that for its whole block (an IPv4 /24; a home's IPv6 /48), 150 a second for all of them, 128 open at once,
  each closed after 10 seconds however slowly it sends. For Phone link: 1 a second for one address (20 at once), 100 for all.
  An address's first 12 connections have room of their own (100 a second for all new addresses), so a phone on a new address
  gets in while others keep asking; the later ones leave room for those who come for the first time. An address that showed a paired phone's key in the last week has a share of its own; the
  list is kept across a restart, as keyed hashes, never the addresses, and is emptied when the switch goes off.
- What a flood does, measured on a test network: with 60 strangers' networks opening 250 connections a second in all, and with
  240 opening 1,000, a phone on an address never seen before got in at least 24 times of 25 from the first second on, on the page and on
  Phone link, and Studio Lock used up to about 45% of one core, at a low priority. Above roughly 3,000 connections a second it answers
  no faster, to spare your processor, so phones wait or fail. Thousands of networks at once can use up the room of new
  addresses too: then only a phone on an address seen in the last week gets in. And enough traffic fills your internet line,
  which nothing on this computer can prevent.

**Who can turn it on and off**

- On: only you, with its own Yes in a Studio Lock box that names your page's two words. That Yes never comes with any other
  permission, and it also shows the first code. There is no command, setting, environment variable, config entry or MCP
  tool that turns it on, and a paired phone can't.
- Off: anyone, at once, on the page or with `studio_lock phone direct off`. On needs every proof below to be good; off needs one
  way to work. It tries them all, each by itself: writing down that this turn-on is over (in two places), making the
  marker another file, emptying it, replacing it, and taking the turn-on out of phones.json. So a locked or damaged file, a full disk, a
  folder that can't be written, or a program that holds one of these files open doesn't keep it on. Then Studio Lock reads the
  files again. If they still say on, it says "It is still on" and why, on the page and in the terminal (which then ends with
  an error), and keeps trying while it runs.
- Connections from outside are closed and the router is asked to close the port; if it doesn't confirm, the page and the
  command say so, with the time the port closes by itself. Break the glass and Undo setup turn it off too, and Restore never
  turns it back on.
- Each turn-on has its own random number, in phones.json (signed with person.key) and in a small marker file. It is on only while both
  name the same one, the marker is the very file that was written then, unchanged since (the system's own change time says so,
  on Windows too), and nothing says that this turn-on is over. An edited, damaged or unreadable file, a missing key, or an old
  copy of any of these files put back reads as off. On Windows it can't be turned on where the drive doesn't say when a
  file last changed (FAT drives).
- One old copy does count: a whole drive put back from an image or a snapshot taken while the switch was on brings everything back
  as it was, this switch too. After restoring one, look at the switch and turn it off if you don't want it.
- If it goes off by itself because one of those files was changed, one line in audit.jsonl and one on the page say so.
- It belongs to the network you turned it on in (your router's hardware address, kept as a keyed hash). On any other network, a
  laptop's for example, it stays "Not connected" and that router is never asked for anything. The same goes for a new router
  at home. The page says so in one line: turn it off and on to use it there.
- On, off and a changed public address each leave one line in audit.jsonl, without the address. If Studio Lock ever sees it on
  without a Yes in that log, it writes that down too.
- **What a program running as you can still do:** the same-user limit above holds here too. A program made for it could read
  person.key, sign a turn-on and write the marker itself, delete that audit line, or change studio_lock.py. It could also open a port on your
  router with no help from Studio Lock at all. These checks stop accidents, honest agents, and old or edited files; they
  are no wall against hostile software running as you.

**What it asks your router**

- Only while the switch is on, on its own network, and only while a phone is paired or a code shows. PCP (RFC 6887), then NAT-PMP
  (RFC 6886), both sent to your computer's default gateway alone. Then the standard UPnP search: sent to the gateway and
  to 239.255.255.250, the group address every UPnP device on your local network hears (it says only that something looks
  for a router). Only an answer from the gateway's own address that points back at the gateway is used; the rest is
  dropped. For a public IPv6 address, a PCP or UPnP opening. To know the network, one empty packet may go to the gateway.
- One port each for the browser page and Phone link, asked for 10 minutes at a time and renewed about every 5 (up to 2 hours
  on a router that gives longer than asked; one that opens ports only for good isn't used). An ordinary stop of Studio
  Lock closes them. After a crash they are closed at its next start, by `phone direct off`, or by the router when the time is up.
- A port someone else has (another computer, a rule you made) is never changed or removed. A router that can't say whose a port
  is gets no request at all.
- Every answer is treated as hostile: size and time limits, each field checked, no XML document types or entities, no redirects.
- The address must be really public. Behind a provider's shared address (carrier NAT) or a second router there is no
  way in; the page says "Not connected" and shows no code.
- Studio Lock believes the address its own router gives. A router someone else controls could give a wrong one, as it could
  already redirect any of your traffic.

**Limits to know**

- When your public address changes, a phone paired in its browser is left behind: its page was at the old address. Show a
  new code and pair again. Phone link phones connect again at home, or by Tailscale, but not at the new address.
- At home on your own Wi-Fi, some routers don't let a phone use the public address. The browser page then opens only on
  mobile data; Phone link also carries your home addresses, so it works.
- On Windows, the firewall decides by program. If Python is already allowed (Phone link asks for the same), nothing new is
  asked. If not, Windows shows its own question the first time a phone listener opens, and allowing it may need an
  administrator; Studio Lock can't answer it and never asks for administrator rights. Windows 11 blocks that Python from
  the moment its question opens until you allow it. While a rule blocks it on the kind of network you are on, the page says
  "Not connected" and why, at the next code or within minutes. Windows ends background programs without telling them when you sign
  out or shut down; the port then closes when its 10 minutes are up.

## Phone link

The full protocol is in [PHONE-LINK.md](PHONE-LINK.md). In short:

- **Off by default.** Off, it opens no port and sends nothing. On, it listens on port 47823 (TCP, plus UDP for
  discovery) and answers only your own networks' addresses, unless you turn on the override (the owner's switch, above): private ranges, link-local, loopback, unique local
  (including Tailscale's `fd7a:115c:a1e0::/48`), `100.64.0.0/10` only when this computer runs Tailscale (internet
  providers also use that range for carrier-grade NAT, shared with their other customers), and up to 16 ranges you add
  to config.json, each inside a private, link-local, shared or unique local range: config.json can never add a
  public range. Python's standard library can't tell which network interface is public, so each connection is judged
  by its source address; on a network you share with strangers they can reach the port and can try to slow it down,
  but can't get past the handshake without a paired phone's key.
- **Windows firewall.** When Windows asks whether Python may accept connections, choose Private networks only.
- **TLS with a pre-shared key, from Python's own ssl module.** TLS 1.3 with an external PSK and (EC)DHE (psk_dhe_ke;
  a client offering PSK without (EC)DHE is refused), or TLS 1.2 with `ECDHE-PSK-CHACHA20-POLY1305` only. No plain
  PSK, no session tickets, no compression, no renegotiation. No hand-written cryptography: keys are derived with
  HMAC-SHA256, and TLS is OpenSSL's.
- **Pairing** happens once per phone: a QR code shown only after your yes (the box, or the terminal), holding a secret that
  works for one connection and for 10 minutes. Inside that encrypted connection the phone gets its own key and id. On
  the dashboard the code goes only to the page that asked for it (a session key held in memory, never in a file),
  and only until it is used. Every pairing is shown as "Paired: <phone name>, just now" in the terminal and on the
  page, with one click (or `studio_lock phone forget`) to undo it, and a phone that scans an already used code is told
  so. A program running as you that reads the dashboard's key could race you to the code; you would then see an
  unknown phone paired "just now" and your own phone would be told the code was used. A pairing that runs out with no
  phone paired turns Phone link off again (only if that pairing turned it on). The page that asks shows two words
  that the question repeats, and two requests at once cancel both.
- **Keys.** Every phone secret is derived from person.key, so a phone's key has exactly person.key's protection and
  phones.json holds no secret. Replacing person.key unpairs every phone.
- **What a phone can do:** read the report (redacted), ask for less ("I'm using it", "Pause new jobs") and move a
  waiting job in line, the same signed change as `priority nudge`. Moving a job is allowed from a phone because the
  phone's key meets person.key's bar and pairing needed your yes. A phone can't give agents more
  room, set priority levels or change settings.
- **A restart never unpairs a phone.** Only removing that phone or turning Phone link off tells it "revoked"; a restart
  just closes the connection and the phone connects again. An answer line is at most 1 MiB.
- **Revocation:** `studio_lock phone forget NAME` refuses that phone's next handshake at once and ends its open
  connection within 2 seconds; `studio_lock phone off` closes the port.
- **Failures look alike:** an unknown identity fails exactly like a wrong key, so the handshake reveals nothing about
  which phones are paired.
- **Limits:** 32 connections in their handshake (8 per address, an IPv6 /64 counting as one; when full, a
  connection that hasn't named a paired phone or the open pairing is closed first), a 3-second handshake, 8 finished connections (4 per address), 120 idle seconds, 16 KB per request, 1
  request a second after a burst of 20, and an address with 10 failed handshakes in a minute refused for a minute
  (counted per identity on an address several paired phones share). Discovery answers only a probe that proves a
  paired phone's key, once per nonce, at most 50 answers in 10 seconds, and never announces the computer.
- **Away from home:** your own VPN (Tailscale works as is). There is no B7 relay. Don't forward the port on your
  router; public addresses are refused anyway, unless you turn on the override (the owner's switch, above).
