# Phone link, protocol version 2

Phone link lets a phone app (B7 Launcher is the one built for it; the protocol is open and any app may speak it) see
Studio Lock on a computer and ask it for less: "I'm using it", "Pause new jobs", and moving a waiting job up the line.
This page is precise enough to build a client from. The server is `studiolock/phone_server.py` (who gets in) and
`studiolock/phone_session.py` (the messages); its tests are `tests/test_phone.py`, and `tests/phone_client.py` is a
small client written from this page alone.

## The promises

- **Off by default.** While Phone link is off, Studio Lock opens no port and sends nothing. Only the person at the
  computer turns it on: "Pair a phone" on Studio Lock's page, or `studio_lock phone pair` in a terminal. Both need a Yes
  in a Studio Lock box on their own screen (on Linux, where no box can open, a yes typed at the terminal).
- **Only listening, never calling out.** No relay, no cloud, no B7 server, no account. Studio Lock answers
  connections and discovery probes; it never starts a connection.
- **Your own network only.** It answers addresses on your own networks (below) and closes anything else before reading a
  byte.
- **Encrypted, for phones you paired.** TLS with this computer's own certificate, which the phone knows from the QR
  code, and inside it a key that only that phone and that computer have.
- **Never more than the report.** A phone reads the same document as `studio_lock report`, with every text in it
  redacted the way the report is. Studio Lock never has agent tokens, API keys or model traffic, so it can't send them.
- **A phone only asks for less**, plus moving a waiting job in line, as the person does on the page. It can't
  give agents more room or change settings.

## Requirements on the computer

Nothing to install: it works on every Python that Studio Lock runs on (3.8 and newer). The computer's certificate is made
by what the system has: Windows PowerShell, which is part of Windows 10 and 11, and elsewhere the `openssl` program,
which macOS and Linux bring. Where that is missing, the page's card and `phone pair`, `phone on` and `phone serve` say so
in a sentence, and everything else in Studio Lock keeps working.

**There is nothing to keep open.** While Phone link is on and a phone is paired, the small server behind Studio Lock's
page stays in the background and answers phones. After a restart of the computer the first job Studio Lock runs brings
it back, and so does opening the page. It is no system service and no login item. With Phone link off, or the last
phone forgotten, it ends half an hour later, or half an hour after the last look at the page. `studio_lock phone serve`
answers from a terminal instead, for whoever wants to watch. Whichever has the port first answers; the others leave it
alone.

**Windows firewall.** The first time Phone link listens, Windows asks whether Python may accept connections. Choose
**Private networks** only (your home network), never Public. If you said no by mistake, allow Python for Private
networks in "Allow an app through Windows Firewall".

## Commands

```
studio_lock phone pair [--port N] [--host IP ...]   turn it on and show a QR code (once, 10 minutes); the person only
studio_lock phone on                                 back on for the phones already paired; the person only
studio_lock phone off                                close it now (paired phones are kept); anyone
studio_lock phone list                               paired phones, their names, short ids and last seen
studio_lock phone forget NAME|ID                     that phone can't connect any more, at once; anyone
studio_lock phone serve                              answer paired phones from this terminal while it runs
```

Turning off and forgetting ask for less, so anyone may do them (like "Pause new jobs"). The report carries
`"phone": {"on": true|false, "phones": N}`: never names, ids or keys.

## The QR code

The QR code holds one URI, UTF-8, byte mode, error correction level M:

```
b7sl://pair?v=2&id=<machine id>&n=<name>&h=<addresses>&p=<port>&s=<pairing secret>&i=<pairing id>&c=<fingerprint>
```

Fields come in this order, joined by `&`, each `key=value`. A client must not rely on the order, must ignore keys it
doesn't know, and must refuse a URI whose `v` it doesn't support, or whose `c` is missing or is anything but 43 characters
that decode to 32 bytes: without it the phone can't tell this computer from another.

| Key | Format | Meaning |
|---|---|---|
| `v` | decimal integer, `2` | Protocol version. Refuse anything else (tell the person to update the app). |
| `id` | exactly 32 lowercase hex characters (`[0-9a-f]{32}`) | The computer's lasting id, the report's `machine.id`. Group and remember computers by it. |
| `n` | percent-encoded UTF-8 (RFC 3986, every byte outside `A-Z a-z 0-9 - . _ ~` encoded, a space as `%20`), at most 64 characters encoded | The computer's name to show (`machine.name`). Display only; may be cut short. |
| `h` | comma-separated list of 0 to 8 addresses, no spaces | Addresses to try, in this order: home network IPv4, then Tailscale (or another VPN range from config) IPv4, then IPv6. IPv4 in dotted decimal (`192.168.1.20`). IPv6 in RFC 5952 compressed form, **without brackets** and without a zone (`fd7a:115c:a1e0::5`). Link-local and loopback addresses are never listed. May be empty (then the person types an address). |
| `p` | decimal integer, 1024 to 65535 | TCP port for the link and UDP port for discovery. Default 47823. |
| `s` | base64url (RFC 4648 section 5) **without padding**, exactly 43 characters | The 32-byte pairing secret. Use it once, as the `key` of the pairing connection ("Who the phone is"), then forget it. |
| `i` | exactly 16 lowercase hex characters | The pairing id: the pairing connection says it is `p:<i>`. |
| `c` | base64url without padding, exactly 43 characters | The SHA-256 of the computer's certificate (its DER bytes, as TLS sends them). Refuse any other certificate, and keep `c` with the phone's key. |

The code works once and for 10 minutes. Every new code has a new `i` and `s`, and only the newest works. Treat it like
a password: never log it, never upload it.

Worked example (this exact string is checked by the tests; the secret is the bytes 0x00 to 0x1f):

```
b7sl://pair?v=2&id=8f14e45fceea167a5a36dedd4bea2543&n=Studio%20PC&h=192.168.1.20,100.101.102.103,fd7a:115c:a1e0::5&p=47823&s=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8&i=0123456789abcdef&c=ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8
```

Parsed: id `8f14e45fceea167a5a36dedd4bea2543`, name `Studio PC`, addresses `192.168.1.20`, `100.101.102.103`
(Tailscale), `fd7a:115c:a1e0::5` (Tailscale IPv6), port 47823, secret `000102...1e1f` (32 bytes), pairing id
`0123456789abcdef`, fingerprint `202122...3e3f` (32 bytes).

## TLS

Every connection is ordinary TLS, and the computer shows its own certificate: self-signed, ECDSA P-256, made once on this
computer, valid for a hundred years, with the name "Studio Lock" and nothing about the computer or its person.

- **The phone checks one thing: the SHA-256 of the certificate it got (DER) is `c` from the QR code.** No names, no
  authorities, no dates. It checks before it sends anything, and closes when it differs. A phone that skips this check
  would give its key to anyone.
- TLS 1.3, or 1.2 where one side has no 1.3. In 1.2 only `ECDHE_ECDSA` suites with AES-GCM or ChaCha20-Poly1305; CBC and
  suites without a fresh key exchange are refused (tested). So a key stolen later can't decrypt recorded traffic.
- No session tickets and no resumption: every connection proves everything again. No compression, no renegotiation.
- The computer asks for no client certificate. The phone proves who it is inside TLS (next).

**Android** needs no extra library: the platform's own `SSLContext` with an `X509TrustManager` whose
`checkServerTrusted` hashes `chain[0].encoded` with SHA-256, compares it with `c`, and throws `CertificateException` when
it differs, whatever else is true of the certificate. Leave its `getAcceptedIssuers` empty, and set no host name check on
a raw `SSLSocket` (it has none by itself). Finish the handshake (`startHandshake()`) before writing. TLS 1.3 is in
Android 10 and newer; older ones use 1.2.

## Who the phone is

The phone's first line inside TLS, sent within 3 seconds of connecting, handshake included:

```
{"op":"auth","id":1,"who":"d:<32 hex device id>","key":"<43 base64url characters>"}
```

`who` is `d:` and the phone's id with its own key (both from the pairing answer), or `p:` and the QR code's `i` with its
`s`. The line is at most 1 KB. The phone may send its next request right behind it without waiting.

- It is right: `{"v":2,"id":1,"ok":true}`, and the connection goes on with "Pairing" or "Messages".
- Anything else, a wrong key, a name nobody has, a code that ran out, a forgotten phone, another request:
  `{"v":2,"id":1,"ok":false,"error":"not_known","message":"..."}`, always the same, and the connection closes. The phone
  can't tell which, by design. Before a right proof the computer answers nothing else.
- A code that was used already is the one exception: see "Pairing".

### Keeping the key on the phone

1. When pairing answers, wrap the 32-byte key at once with an AES-GCM key that lives in Android Keystore
   (non-exportable, StrongBox where the phone has it), store only the wrapped bytes and the IV, and zero the
   plaintext array.
2. For each connection, unwrap it after the certificate was checked, send it, and zero the array.
3. Never log, back up, sync or export the key. Exclude it from Android backups.
4. Forgetting the computer in the app deletes the wrapped key.

## Pairing

1. Scan the QR code. Try the addresses in `h` in order (see "Finding the computer"), TCP to port `p`.
2. TLS, the check of `c`, then the proof with `p:<i>` and `s`. The first connection that proves the code **burns** it: no
   second connection can pair with it, even if this one goes no further. A later connection that proves the same code
   (until it runs out) gets
   `{"v":2,"id":1,"ok":false,"error":"code_used","message":"This code was already used by another device; check the Studio Lock window"}`,
   then the connection closes. Show that message: it means something else scanned the code first, and the person
   should check the computer.
3. Within 30 seconds send:
   ```
   {"op":"pair","id":2,"name":"Pixel 8"}
   ```
   `name` is what the person will see in `studio_lock phone list` (printable text; cut to 40 characters; secrets in it
   are redacted). `{"op":"hello"}` may come first.
4. The answer, then the server closes the connection:
   ```
   {"v":2,"id":2,"ok":true,"device":{"id":"<32 hex>","name":"Pixel 8"},"who":"d:<32 hex>",
    "key":"<43 base64url characters, no padding: 32 bytes>","machine":{"id":"<32 hex>","name":"Studio PC"},"port":47823,
    "c":"<the QR code's c>"}
   ```
5. Store `who`, `key` (wrapped, as above) and `c`, the machine id and name, the port, and the address that worked.
   From now on connect with these.

Errors here: `code_used` (above), `not_paired` (anything but `hello` or `pair`), `too_many_phones` (16 are paired
already, or the code was closed or Phone link turned off meanwhile). If pairing fails after the proof, the code is
spent: the person asks for a new one.

**What the person sees.** The page or the terminal that asks for a code shows a 4-digit number, and the Studio Lock
box shows the same number: so the person can tell their own request from one an agent made at that moment, and says No
when the numbers differ. The QR code goes only to the page or terminal that asked, and the page takes it away once it
is used or runs out. When a phone pairs, the terminal says `Paired: <phone name>, just now`, with the command that
undoes it (`studio_lock phone forget <id>`); the page says it too, with a Forget button. The remaining limit is the
usual one: a program running as the person could read `person.key` (below) and race the person to the code; the person
then sees a phone they don't know paired "just now", their own phone is told the code was used, and one click forgets
it.

With no phone paired and no code open there is nobody to answer, and Phone link is off by itself: a code that runs out
with no phone paired turns it off again. A used code is kept 35 seconds past its end, so a phone still inside its 30
seconds can finish.

## Messages

Inside TLS, both sides send **one JSON object per line** (UTF-8, `\n` ends each line, no `\n` inside). The
client sends requests; the server answers each in order, one line each. The only line the server sends unasked is the
revocation notice.

A request line is at most 16 KB. An answer line is at most 1 MiB (1,048,576 bytes, its `\n` included), so a client may
stop reading there. A report that would be longer has its longest lists cut short, and names them in the report's `cut`
(for example `"cut":["waiting"]`); an answer that still doesn't fit is the error `too_large`, and the connection goes on.

Request: `{"op":"<name>","id":<number or string, at most 64 characters, optional>, ...}`

Answer: `{"v":2,"id":<the request's id>,"ok":true, ...}` or
`{"v":2,"id":<id>,"ok":false,"error":"<code>","message":"<text for a person>"}`

| op | Request fields | Answer fields |
|---|---|---|
| `hello` | | `protocol` (2), `studio_lock` (version), `machine` {`id`, `name`}, `device` {`id`, `name`}, `ops` (the ops this connection may use) |
| `ping` | | nothing more |
| `report` | | `etag` (16 hex), `report` (the report, schema 1, described in "The report"; redacted) |
| `watch` | `etag` (from the last report), `seconds` (1 to 30, default 30) | waits until the report differs from `etag` or the time is up: `changed` true with `etag` and `report`, or `changed` false with `etag` |
| `mode` | `mode`: `using` or `paused` | `mode` {`mode`, `set`, `until`, `by`} |
| `reorder` | `move`, `before`: two waiting jobs' `name`s from `report.waiting[]` | nothing more: `move` now goes before `before` |

Use `watch` in a loop for live updates: one open request at a time, a fresh `watch` as soon as one answers. The report
is computed at most every 2 seconds for all phones together. `etag` ignores `time`, `live` and `graphics` (the
processor and memory now), each running job's `memory_now_gb` and the numbers in a waiting job's `why`, so `watch`
answers when something a person would notice changed; poll `report` every 10 to 30 seconds when the live numbers matter.

Error codes: `bad_request` (not JSON, no op, wrong fields), `unknown_op`, `too_large` (a request line over 16 KB, and
the connection then ends; or an answer that would be over 1 MiB, and it goes on), `slow_down` (see limits), `busy`
(Studio Lock's board is busy; ask again in a second), `unavailable` (the computer's config is broken; only the full
Studio Lock 4 sends it), `loosen` (with `how`: the command the person types, for example `studio_lock mode normal`; a
phone can't give agents more room), `lockdown` (the person broke the glass; only `paused` is allowed until they run
`studio_lock restore`), `not_waiting` (that job started or left the line), `not_known`, `not_paired`,
`too_many_phones`, `code_used`, `revoked`.

The `id` of a request is echoed only when it is a string of at most 64 characters or a whole number up to 2^53;
anything else comes back as `null`. A request nested too deeply to read is a `bad_request`.

**Revocation.** When this phone is removed, or Phone link is turned off, a connected phone gets
`{"v":2,"ok":false,"event":"revoked","error":"revoked","message":"..."}` and the connection closes within 2
seconds (a `watch` in progress ends the same way). New connections get `not_known` at once. The app should say the
computer forgot this phone and offer to pair again.

**A closed connection means reconnect.** `revoked` is sent for those two reasons only. When Studio Lock stops, restarts
or updates, or the computer sleeps, the connection simply closes with no event, in the middle of a `watch` too. Keep
the key and connect again: at once, then after 1, 2, 4 and up to 30 seconds. Never forget a pairing because a
connection closed, a handshake failed or the answer was `not_known`; only `revoked`, or the person, ends it. (After
`not_known`, tell the person that the computer doesn't know this phone and offer to pair again.)

## The report

It is what `studio_lock report` prints. **Every field may be missing, `null` or an empty list, and a client must cope
with that**: it shows what is there and leaves out the rest. New fields may appear at any time.

What this version sends:

| Field | What it holds |
|---|---|
| `schema`, `studio_lock`, `time`, `host` | 1, the version, when it was made, the computer's network name |
| `machine` | `id`, `name`, `cores`, `memory_gb`, `floor_gb` (memory that always stays free), and the older `keep_*` and `budget_*` |
| `live` | `cpu_percent`, `free_memory_gb`, `commit_gb`, `commit_limit_gb`; `gpu_percent` is always `null` |
| `graphics` | `kind`: `card` (one with memory of its own), `shared` (it uses the computer's memory), `unreadable` or `none`; `free_gb` and `total_gb` for a `card`, else `null`; `words`, a line for people, or `null` |
| `booked` | `cores`, `memory_gb`, `gpu` of the jobs that run |
| `mode`, `lockdown` | `mode`, `set`, `until`; `lockdown` is `null`, or `{"since": ...}` while the glass is broken (`since` may be `""`) |
| `running[]` | `owner`, `project`, `agent` (the AI tool, or `null`), `job`, `type`, `resources`, `cpu`, `memory_gb`, `memory_now_gb`, `gpu`, `since`, `minutes`, `ticket`, `hold`; `paused` and `paused_why` while it is paused; `expected_minutes` is always `null` and `late_minutes` always 0 |
| `waiting[]` | the same as far as it applies, and `position`, `name` (what `reorder` takes; any text), `why` (a sentence) |
| `resources[]` | `name`, `note`, `down`, `held_by` (`owner`, `job`, `since`), `gpu` |
| `week` | `days`, `down_minutes`, `owners`: jobs, hours, waits and failures of the last 7 days |
| `phone` | `on`, `phones` |
| `agents` | always an empty list |

What the full Studio Lock 4 sends and this version doesn't, so a client may not find it:

- at the top: `disk`, `guard`, `observe`, `observe_until`, `offers`, `presence`, `priorities`, `service`, `settings`,
  `tickets`; and its `graphics` holds other fields: `cards` (a list), `unified`, `graphics_stale`;
- in `live`: `heat`, `memory_pressure`; in `machine`: `rules`, `v4_owners`; in `resources[].held_by`: `ai`;
- in `running[]` and `waiting[]`: `agent`, `agent_version`, `ai`, `model`, `effort`, `effort_from`, `lane`, `ready_by`,
  `disk_gb`, `gpu_gb`, `gpu_card`, `gpu_shared`;
- in `running[]`: `likely_stuck`, `stoppable`, `paused_held`; in `waiting[]`: `level`, `parts`, `priority`, `project_level`,
  `score`.

## Limits

- Connections that haven't proved who they are: 64 at once, 8 per address (an IPv6 address counts as its whole /64). When
  full, one is closed to make room: one that sent nothing yet (or one that did, when those are the larger part), from the
  busiest address, the oldest; and last of all one from an address where a paired phone proved itself before. So someone
  holding connections open, even from many addresses, can't lock a phone out. A phone whose connection closes in that
  crowd tries again.
- 60 new connections from one address in 10 seconds; more are closed at once. An address where a paired phone proved itself
  before has no such limit.
- 3 seconds for the TLS handshake and the proof together; 1 KB for the proof's line.
- Connections that proved it: 8 at once, 4 per address; over that, a new one is closed. A connection idle for 120 seconds is
  closed (a `watch` counts as activity).
- 16 KB per request line; over that, `too_large` and the connection ends. 1 MiB per answer line ("Messages").
- 20 requests at once, then 1 per second (a token bucket); over that, `slow_down`.
- An address with 10 wrong proofs in a minute is refused for a minute. A connection closed to make room, or one that never
  said who it was, doesn't count. An address that several paired phones have connected from (a VPN or router that
  forwards for them) is never refused as a whole: there the limit counts per `who`.
- 16 paired phones.
- Discovery: 5 probes per address in 10 seconds, 500 probes checked from everyone in 10 seconds, 50 answers in 10
  seconds.

## Finding the computer

Try, in order, each with a short timeout (2 to 3 seconds) and stop at the first that completes the TLS handshake with the
right certificate:

1. The address that worked last time.
2. On the home Wi-Fi: the home network addresses from the QR code. Away from home (mobile data, other Wi-Fi):
   the Tailscale addresses first (`100.64.0.0/10`, `fd7a:115c:a1e0::/48`).
3. The other addresses from the QR code.
4. Discovery (below), on the home Wi-Fi only.

**Discovery** finds the computer after its home network address changed. It works only on the local network
(broadcast); over Tailscale and other VPNs there is no broadcast, and the Tailscale address is stable anyway.

The phone sends a 52-byte UDP probe to port `p` at the broadcast address (`255.255.255.255`, and the subnet's
broadcast) and to `ff02::1` for IPv6:

```
probe  = "SLD1" (4 bytes) || nonce (16 random bytes, new each time) || HMAC-SHA256(discovery key, "probe" || nonce) (32 bytes)
answer = "SLR1" (4 bytes) || port (2 bytes, big-endian) || HMAC-SHA256(discovery key, "answer" || nonce || port) (32 bytes)
discovery key = HMAC-SHA256(device key, "studio-lock phone link v1" || 0x00 || "discovery key")
```

(`"probe"` and `"answer"` are the ASCII bytes, no terminator.) The computer answers to the probe's source address and
port, only when the tag proves a paired phone's key, only once per nonce, within the discovery limits above. It never answers anything else and never announces itself. The phone checks the answer's HMAC with its own
nonce, then connects by TLS to the answer's source address and port. The probe carries no identifier: the computer
tries each paired phone's key.

## Your own networks, and away from home

Studio Lock listens on every interface while Phone link is on, but answers only these source addresses:
`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`, `127.0.0.0/8`, `::1`, `fc00::/7` (includes
Tailscale's `fd7a:115c:a1e0::/48`), `fe80::/10`, and `100.64.0.0/10` only when this computer runs Tailscale. Anything
else is closed before a byte is read.

What `100.64.0.0/10` means: it is Tailscale's address range, but it is also the "shared address space" internet
providers use for carrier-grade NAT, where other customers of the same provider can have addresses in it. So Studio
Lock answers it only when this computer itself runs Tailscale (a network interface named for Tailscale, or an
address in Tailscale's own IPv6 range `fd7a:115c:a1e0::/48`, which no provider hands out). Otherwise it is answered
only if the person adds it to `config.json` (below).

**Away from home, use your own VPN.** With Tailscale on the computer and the phone, it just works: the QR code already
carries the computer's Tailscale address, and the phone tries it first when it is not on the home Wi-Fi. The computer
has to be on. Another VPN (WireGuard, ZeroTier, a router's
VPN) works the same way if its addresses are in the list above; if not, add its range to `config.json`:

```json
{"phone": {"networks": ["10.147.17.0/24"]}}
```

Each range must lie inside a private (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), link-local, shared
(`100.64.0.0/10`) or unique local (`fc00::/7`) range; anything public (any range the internet routes, including
`0.0.0.0/0`) is ignored, and at most 16 ranges count. So config.json can never open Phone link to the internet. The
person can also put the VPN address in the code with `studio_lock phone pair --host 10.147.17.5`. Never forward the
port on your router: public addresses are refused anyway.

What Studio Lock can and can't tell: Python's standard library can't tell which network interface is public, so
Studio Lock judges each connection by its source address, not by the interface it came in on. On a network you share
with strangers (a cafe, a dorm, an office), they are "your network" too. They can reach the port and see that
something answers TLS there, with a certificate that says "Studio Lock"; without a paired phone's key they hear only
`not_known`, repeated failures are refused for a while, and connections held open are closed to make room for your phone.
They can still slow it down by flooding it.
Turn Phone link off on such networks if you like (`studio_lock phone off`).

### The full Studio Lock 4

The full version speaks version 1, so a phone paired with one of the two has to pair again after a change to the other.

## Keys, for reviewers

`phone.pem`, in the same folder as `person.key` (below) and for that user alone, holds this computer's certificate and
its private key. The system makes it when the person first turns Phone link on; the key comes to Studio Lock through a
pipe, never on a command line or in a temporary file, and Windows keeps no copy.

Every phone secret is derived from `person.key` (a random key made on this computer) with HMAC-SHA256 and a label, so
no other secret is stored and a phone's key has exactly `person.key`'s protection. It lies in the person's private
folder, beside Studio Lock's own (`~/.studio-lock-private`; on Windows it may be in their profile), for that user
alone:

```
pairing secret = HMAC-SHA256(person.key, "studio-lock phone link v1" 0x00 "pairing secret" 0x00 <pairing id> 0x00 <expiry, unix seconds>)
device key     = HMAC-SHA256(person.key, "studio-lock phone link v1" 0x00 "device key" 0x00 <device id>)
```

`phones.json` (on or off, port, paired phones' ids and names, a pairing in progress) holds no secret and is signed with
`person.key`, over `phone.pem` too. When one of the three is changed, damaged or lost outside Studio Lock, Phone link is
off; turning it on again makes a new certificate, and every phone must pair again.

**What no box can prevent.** Any program that runs as the person can turn Phone link on without a box and without a Yes:
it reads `person.key` and signs a `phones.json` of its own, or puts an older one back. With that key it can also pair a
phone, or act as one that is paired. So the box stops an agent that keeps to Studio Lock's page and commands, not a
program that sets out to get around it. What that means: such a program already has the person's own rights on this
computer and could open a port or send files anywhere without Studio Lock. Through Phone link it gains only what Phone
link gives: the report, a stricter switch, a job's place in line. Phone link protects from the network and from other
users of the computer, not from the person's own programs.

Test vectors (person.key = 64 ASCII `0` characters, device id `00112233445566778899aabbccddeeff`, nonce = bytes
0x00 to 0x0f, port 47823):

```
device key     5828ab0695b26f3c9a69e42e4ad11df0b89fe160f9a446b78e3103f1b66d331d
  as sent      WCirBpWybzyaaeQuStEd8Lif4WD5pEa3jjED8bZtMx0
discovery key  e7f22bf9ee78347a7760c8f209c1f49ed942aa983cc691a38d63749c61ee62b6
probe          534c4431000102030405060708090a0b0c0d0e0f529160f5d84ec924ee9f8452e2a19fd059b520478093c7d11555df3566cb97c2
answer         534c5231bacf7d35d5b9226f2a8e552402b4371a94653eb5c745254d410abffc6e1771dbfb99
```

## Versioning

- The QR code's `v` and every answer's `v` are the protocol version, now 2. A change that a client can't ignore raises it.
- New ops, new answer fields and new error codes may be added within version 2. Clients ignore fields they don't know
  and treat an unknown error code like its `message`.
- `hello`'s `ops` lists what this server and this connection allow; check it before offering a feature.
- The report inside has its own `schema` ("The report").

### From version 1 to 2

Version 1 never left its trials, and nothing answers it any more.

| | Version 1 | Version 2 |
|---|---|---|
| TLS | a pre-shared key (needed Bouncy Castle) | an ordinary certificate, checked by its fingerprint (the platform's TLS) |
| QR code | `v=1`, `i=slp1:p:<16 hex>` | `v=2`, `i=<16 hex>`, and new: `c`, the fingerprint |
| Who the phone is | the TLS-PSK identity `slp1:p:...` or `slp1:d:...` | the first line inside TLS, `auth`, with `p:...` or `d:...` and the key |
| Nobody it knows | the TLS handshake fails | the answer `not_known`, then the connection closes |
| `code_used` | sent unasked after the handshake | the answer to `auth` |
| Pairing answer | `identity` | `who` in its place, and `c` |
| To keep | identity, key | who, key, `c` |

The keys, discovery, every other message and the report are the same, and so are the limits but for the connections that
may be arriving at once (64, not 32); every answer's `v` is 2.
