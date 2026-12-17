# Security

## Reporting a problem

Please report a security problem privately: use "Report a vulnerability" on this repository's Security tab on GitHub.
If that isn't available, open an issue that says only that you have a security report (no details), and we will
reach you privately. Every report is credited in the changelog unless you ask us not to.

## What Studio Lock promises

- **No open ports and nothing sent anywhere without your permission.** Turn on Phone link to see Studio Lock in B7
  Launcher: encrypted, on your own network, and only with phones you pair. With Phone link off, the only thing that
  listens is the dashboard, and only while you run it, on 127.0.0.1.
- **No accounts, no cloud, no telemetry.** Studio Lock never starts a network connection. It has no B7 server to talk
  to and no relay.
- **It never stops a job on its own**, and it never reads or stores agent tokens, API keys or model traffic. Job names
  and commands it keeps are redacted (tokens, passwords and keys become `***`), and everything it shows on the
  dashboard or sends to a phone is redacted the same way.
- **Your files are yours.** Its folder and files are readable by your user only (folders 0700, files 0600 on macOS
  and Linux; your own profile folder on Windows).

## Who may do what

Agents run as the same user as you, so nothing on the computer can be truly secret from them. Studio Lock makes
everything that gives agents more room, or opens the computer to a phone, something an agent can't do through any
normal command or by accident:

- Loosening (`mode normal`, priorities, settings, `break-glass`, `restore`, `service install`, Phone link `pair` and
  `on`) asks for a word that Studio Lock shows on your own terminal and reads back from that terminal itself. It is
  refused inside an agent, when standard input isn't a terminal, and when the command isn't the terminal's foreground
  job.
- Asking for less (`mode using` or `paused`, Phone link `off`, `phone forget`) is open to anyone.
- Your settings (priorities.json) and Phone link's state (phones.json) are signed with person.key, a random key
  readable only by your user. A file edited by hand or by an agent's file tool is ignored, and `status` or
  `phone list` says so.

The limit: a program running as you that sets out to get around this (one that reads person.key, or types into a
terminal it drives itself) could. This keeps honest agents honest and makes every change visible in the audit log
(audit.jsonl beside the board); it is not a wall against hostile software running as you.

## Dashboard integrations

`integrate add` (the person only, confirmed at their own terminal) lets Studio Lock's service hand the redacted report
to a program the person chose; Studio Lock itself still sends nothing. Only two shapes pass: an interpreter with an
existing script file, or the person's own compiled program outside system and package-manager folders. Every other
program is refused. The program (when the user could change it), the script, every file named on the line and the
config files node, bun and deno read are fingerprinted and checked before and right after each start; the variables
that make interpreters load extra code are removed. INTEGRATE.md has the details.

The same limit as above applies: person.key, the list of taken-back integrations and the approved files are the
person's own files, so a program running as the person that sets out to change them, or to swap a file between the
check and the start, can get past this. It keeps honest agents honest; it is not a wall against hostile software
running as you.

## The dashboard

It listens only on 127.0.0.1, refuses any other host name (DNS rebinding), needs a fresh random key on every request,
checks the origin before any change, and sends a strict content security policy. The page can only ask for less.
"Pair a phone" on the page only asks: the yes is typed in the terminal where the dashboard was started, and the code
to scan appears only after that.

## Phone link

The full protocol is in [PHONE-LINK.md](PHONE-LINK.md). In short:

- **Off by default.** Off, it opens no port and sends nothing. On, it listens on port 47823 (TCP, plus UDP for
  discovery) and answers only your own networks' addresses: private ranges, link-local, loopback, unique local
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
- **Pairing** happens once per phone: a QR code shown only after your yes at the terminal, holding a secret that
  works for one connection and for 10 minutes. Inside that encrypted connection the phone gets its own key and id. On
  the dashboard the code goes only to the page that asked for it (a session key held in memory, never in a file),
  and only until it is used. Every pairing is shown as "Paired: <phone name>, just now" in the terminal and on the
  page, with one click (or `studio_lock phone forget`) to undo it, and a phone that scans an already used code is told
  so. A program running as you that reads the dashboard's key could race you to the code; you would then see an
  unknown phone paired "just now" and your own phone would be told the code was used. A pairing that runs out with no
  phone paired turns Phone link off again (only if that pairing turned it on). The page that asks shows two words
  that the terminal's question repeats, and two requests at once cancel both.
- **Keys.** Every phone secret is derived from person.key, so a phone's key has exactly person.key's protection and
  phones.json holds no secret. Replacing person.key unpairs every phone.
- **What a phone can do:** read the report (redacted), ask for less ("I'm using it", "Pause new jobs") and move a
  waiting job in line, the same signed change as `priority nudge`. Moving a job is allowed from a phone because the
  phone's key meets person.key's bar and pairing needed your word at the terminal. A phone can't give agents more
  room, set priority levels or change settings.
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
  router; public addresses are refused anyway.
