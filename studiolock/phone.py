"""Phone link: a phone app sees what runs and waits here, and asks agents for less. PHONE-LINK.md is its protocol. This file
has the `phone` commands and what the page's card asks for. It is a part of its own: nothing else in Studio Lock needs it.

Off until the person turns it on, with a Yes in a box on their own screen; off and forget ask for less, so anyone may."""
import ipaddress
import json
import secrets
import signal
import subprocess
import sys
import time
import urllib.parse

from . import jobs, phone_network, phone_qr, phone_server, phone_state, report, serving, tickets

SCAN = "Scan this in B7 Launcher (Connect to Studio Lock) or another app that speaks Phone link."


def _new_code(addresses, port=None):
    """Open a code; the person agreed. Returns (its id, its QR code)."""
    code = phone_state.open_code(port)
    link = code_link(code, report.identity(), addresses)
    return code, phone_qr.code(link.encode())


def code_link(code_id, machine, addresses):
    """What the QR code of the open code says. `machine`: this computer's {"id", "name"}."""
    state, identity, name = phone_state.load(), phone_state.CODE + code_id, machine["name"]
    secret = phone_state.keys(state).get(identity)
    if not secret:
        raise ValueError("another code took the place of this one just now")
    while len(urllib.parse.quote(name, safe="")) > 64:
        name = name[:-1]
    return "b7sl://pair?v=1&id=%s&n=%s&h=%s&p=%d&s=%s&i=%s" % (
        urllib.parse.quote(machine["id"], safe=""), urllib.parse.quote(name, safe=""), ",".join(addresses[:8]), state["port"],
        phone_state.as_text(secret), identity)


# ---------------------------------------------------------------- the page

def for_page():
    """What the page's card shows, and `phone list`. The code itself goes only to the page that asked for it."""
    state, seen = phone_state.load(), phone_state.seen()
    code = state["pairing"]
    return {"why_not": phone_server.why_not(), "on": state["on"], "port": state["port"], "refused": state["refused"],
            "open_code": code["id"] if code and not code["used"] else None,
            "phones": [dict(phone, seen=seen.get(phone["id"])) for phone in state["devices"]]}


def page_asks(asked, agrees):
    """Do what a button on the card asks. `agrees(question, ...)` gets the person's Yes or raises. Returns the answer."""
    what, number = asked.get("what"), asked.get("number")
    if what == "off":
        phone_state.turn(False)
    elif what == "forget":
        phone_state.forget(str(asked.get("phone")))
    elif what == "close":
        phone_state.close_code(asked.get("code"), unused_only=True)
    elif phone_server.why_not() or what not in ("on", "pair") or what == "pair" and type(number) is not int:
        raise ValueError(phone_server.why_not() or "that is no request of Studio Lock's page")
    elif what == "on":
        agrees("phone_on")
        phone_state.turn(True)
    else:
        agrees("pair", number % 10000)
        code, squares = _new_code(phone_network.addresses())
        return {"said": "", "code": code, "squares": squares}
    return {"said": ""}


# ---------------------------------------------------------------- the commands

def command(options, say, agrees):
    """`studio_lock phone ...`. `say(text)` tells the person; `agrees(question, ...)` is their Yes. Returns the exit code."""
    if options.what in ("pair", "on", "serve") and not serving.python_for_phones():
        say(phone_server.why_not())
        return 1
    return {"pair": _pair, "on": _on, "off": _off, "list": _list, "forget": _forget, "serve": _serve}[options.what](
        options, say, agrees)


def _on(options, say, agrees):
    if not phone_state.load()["devices"]:
        say("no phone is paired yet. Use `studio_lock phone pair`.")
        return 1
    if not agrees("phone_on"):
        return 1
    phone_state.turn(True)
    serving.answer_phones()
    say("Phone link is on. Your phones find this computer whenever it is on; there is nothing to keep open.")


def _off(options, say, agrees):
    phone_state.turn(False)
    say("Phone link is off and its port is closed. The paired phones are kept: `studio_lock phone on` turns it on again.")


def _list(options, say, agrees):
    now = dict(for_page(), why_not=None if serving.python_for_phones() else phone_server.why_not())
    if options.json:
        print(json.dumps(now, indent=1))
        return
    say("Phone link is %s." % ("on, port %d" % now["port"] if now["on"] else "off"))
    if now["refused"]:
        say("something else changed its file or its key, so it is off and every phone has to pair again.")
    for phone in now["phones"]:
        print("  %-40s %s  paired %s, last seen %s" % (phone["name"], phone["id"][:8], phone["paired"],
                                                       phone["seen"] or "never"))


def _forget(options, say, agrees):
    word = (options.which or "").strip()
    phones = phone_state.load()["devices"]
    found = [phone for phone in phones if len(word) >= 6 and phone["id"].startswith(word)] or \
        [phone for phone in phones if phone["name"].lower() == word.lower()]
    if len(found) != 1:
        say("%s phones are called %r. `studio_lock phone list` shows each one's name and id." % (len(found) or "no", word))
        return 1
    phone_state.forget(found[0]["id"])
    say("forgot %s. It can't connect any more, and a connection it has now ends within seconds." % found[0]["name"])


def _serve(options, say, agrees):
    """Answer phones from this window instead of from the page's server, for whoever wants to watch it."""
    if not phone_state.load()["on"]:
        say("Phone link is off, so there is nobody to answer. Only the person turns it on: `studio_lock phone pair`.")
        return 1
    python = serving.python_for_phones()
    if python != sys.executable:                        # Studio Lock's own: the same command there, in this window
        try:
            return subprocess.call([python] + tickets.RUNNER[1:] + ["phone", "serve"], env=jobs.placed_environment())
        except OSError as error:
            raise ValueError("%s can't be started: %s" % (python, error))
    say("answering the paired phones while this runs, unless Studio Lock's page does already. Ctrl+C ends it.")
    host = phone_server.Host().start()
    try:
        _wait_until(lambda: False)
    finally:
        host.stop()


def _pair(options, say, agrees):
    """Show a code and say which phone used it. The page's server answers the phone, now and later."""
    if options.port is not None and not 1024 <= options.port <= 65535:
        raise ValueError("--port takes a number from 1024 to 65535")
    addresses = [str(ipaddress.ip_address(text)) for text in options.host or []] or phone_network.addresses()
    number, before = secrets.randbelow(9000) + 1000, {phone["id"] for phone in phone_state.load()["devices"]}
    say("say Yes on your screen only if the box there shows the number %d." % number)
    if not agrees("pair", number):
        return 1
    code, squares = _new_code(addresses, options.port)

    def new_phone():
        return next((phone for phone in phone_state.load()["devices"] if phone["id"] not in before), None)
    try:
        serving.answer_phones()
        print("%s\n%s It works once, for 10 minutes.\nIt has this computer's addresses: %s. `--host ADDRESS` puts another one "
              "in." % (phone_qr.text(squares), SCAN, ", ".join(addresses) or "none was found"), flush=True)
        _wait_until(lambda: new_phone() or (phone_state.load()["pairing"] or {}).get("id") != code)
        phone = new_phone()
        if not phone:
            say("no phone paired. If yours could not connect, another program may have the port: try again with --port.")
            return 1
        say("Paired: %s, just now. It finds this computer whenever it is on. Not your phone? `studio_lock phone forget "
            "%s`." % (phone["name"], phone["id"][:8]))
    finally:
        phone_state.close_code(code)


def _wait_until(done):
    """Wait. Being told to end counts as Ctrl+C, so that a code is closed then too."""
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    while not done():
        time.sleep(0.25)
