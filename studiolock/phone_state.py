"""What Phone link remembers: on or off, the paired phones, the one-time code, and the keys. It runs on every Python that the
rest of Studio Lock does.

phones.json holds no secret and is signed with person.key, together with this computer's certificate: when one of them was
changed by anything else, it counts as off, with no phones. Every phone's key and every code's secret comes from person.key,
so that file and the certificate's key must stay private. PHONE-LINK.md says how.
"""
import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import stat
import time

from . import board, phone_certificate, store

PORT = 47823
MOST_PHONES = 16
CODE_SECONDS = 600
FINISH_SECONDS = 35             # a used code is kept this long past its end, so that its phone can finish pairing
LABEL = b"studio-lock phone link v1\x00"
PHONE, CODE = "d:", "p:"                                # how a phone says who it is: with its own id, or the open code's
CERTIFICATE = "phone.pem"                               # and its key
_OFF = {"on": False, "port": PORT, "devices": [], "pairing": None}


# ---------------------------------------------------------------- the files

def folder():
    """The person's private folder, the same as the full Studio Lock 4's: beside the board's folder, because agents'
    sandboxes may write in that one. On Windows it is in the person's own profile when the board isn't: on the drive itself
    every user may write."""
    place = os.path.dirname(store.board_path())
    if os.name != "nt" or os.path.normcase(place).startswith(os.path.normcase(os.path.expanduser("~")) + os.sep):
        return place + "-private"
    name = "%s-%s" % (os.path.basename(place) or "drive", hashlib.sha1(os.path.normcase(place).encode()).hexdigest()[:8])
    profile = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(profile, "Studio Lock", "private", name)


def file_path(name="phones.json"):
    return os.path.join(folder(), name)


def _is_private():
    """Is the folder a real one that only this user may write in? (On Windows its place takes care of that.)"""
    try:
        info = os.lstat(folder())
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and (os.name == "nt" or info.st_uid == os.getuid() and not info.st_mode & 0o022)


def _text(name):
    """What a private file holds; "" when it isn't there, or no file. One that can't be read, because a virus scanner has it
    open for example, wasn't changed by anybody: that raises BoardError when it lasts for a second."""
    try:
        return store.retried(store.read_text, file_path(name))
    except (FileNotFoundError, store.NotOrdinary):
        return ""
    except OSError as error:
        raise board.BoardError("%s can't be read now (%s). Your phones stay paired" % (file_path(name), error.strerror),
                               "access") from error


def _person_key():
    """The key all others come from; None when there is none that can be trusted."""
    return _text("person.key").strip().encode() or None if _is_private() else None


def certificate():
    """This computer's certificate and its key, as PEM text; "" when there is none."""
    return _text(CERTIFICATE)


def fingerprint():
    """What a phone knows this computer's certificate by, as the protocol writes it."""
    return as_text(phone_certificate.fingerprint(certificate()))


def _signature(key, state):
    text = json.dumps(state, sort_keys=True, separators=(",", ":"))
    return hmac.new(key, LABEL + b"\x00".join([b"phones.json", certificate().encode(), text.encode()]), "sha256").hexdigest()


def load(tries=10):
    """{"on", "port", "devices": [{"id", "name", "paired"}], "pairing": {"id", "expires", "used"} or None, "refused"}.
    Refused: there is a file, but it isn't as Studio Lock signed it, so it counts as off with no phones. Raises BoardError when
    a file can't be read now."""
    for tried in range(tries):                          # the certificate and phones.json are replaced one after the other
        if tried:
            time.sleep(0.02)
        if not os.path.lexists(file_path()):
            return dict(_OFF, devices=[], refused=False)
        state = _signed()
        if state:
            return _settled(dict({name: state.get(name, usual) for name, usual in _OFF.items()}, refused=False))
    return dict(_OFF, devices=[], refused=True)


def _signed():
    """What phones.json holds when Studio Lock signed it, else None."""
    key = _person_key()
    try:
        kept = json.loads(_text("phones.json"))
        state = kept.get("data") if isinstance(kept, dict) else None
        if not key or not isinstance(state, dict):
            return None
        right = _signature(key, state).encode()
    except (ValueError, RecursionError):                # damaged, or nested too deeply: nothing Studio Lock made
        return None
    return state if hmac.compare_digest(right, str(kept.get("sig")).encode("utf-8", "replace")) else None


def _settled(state):
    """The state without a code that ran out. With no phone and no code there is nobody to answer: Phone link is off."""
    code = state["pairing"]
    if code and time.time() >= code["expires"] + (FINISH_SECONDS if code["used"] else 0):
        state["pairing"] = None
    state["on"] = state["on"] and bool(state["devices"] or state["pairing"])
    return state


def change(act):
    """Let act(state) change the state while nobody else does, and save it signed. Returns what act returned. Only a
    certificate that the signed file vouches for is used again."""
    if os.name == "nt":                                 # with the access list of the person's profile: the one Python makes for
        os.makedirs(folder(), exist_ok=True)            # a private folder names its "owner", which the full version refuses
    store.make_folder(folder())
    if not _is_private():
        raise board.BoardError("other users may write in %s, so Phone link won't keep its key there" % folder(), "access")
    with board.locked(10, lock=file_path("phones.json.lock")):
        state = load()
        if not os.path.lexists(file_path("person.key")):
            store.write_text(file_path("person.key"), secrets.token_hex(32), lasting=True)
        key = _person_key()
        if not key:
            raise board.BoardError("%s can't be read" % file_path("person.key"), "access")
        if state.pop("refused") or not os.path.lexists(file_path()):
            store.remove(file_path(CERTIFICATE))
        said = act(state)
        store.write_json(file_path(), {"data": _settled(state), "sig": _signature(key, state)})
    return said


def has_phones():
    """Is Phone link on with a phone paired? Every job asks: it costs next to nothing."""
    state = load(tries=1)
    return bool(state["on"] and state["devices"])


def may_write():
    """May this program write here? An agent's sandbox may not, and a server started inside it could answer nobody."""
    tried = file_path("may-write-" + secrets.token_hex(6))      # its own name each time: one left behind stands in nobody's way
    try:
        os.close(store.create(tried))
    except OSError:
        return False
    store.remove(tried)
    return True


def summary():
    """What the report says: on or off and how many phones, never which."""
    try:
        state = load()
    except board.BoardError:                            # the rest of the report doesn't need it
        state = _OFF
    return {"on": state["on"], "phones": len(state["devices"])}


# ---------------------------------------------------------------- keys

def derived(key, *parts):
    """The secret for one purpose, made from a more general one."""
    return hmac.new(key, LABEL + b"\x00".join(str(part).encode() for part in parts), "sha256").digest()


def keys(state):
    """{who a phone says it is: its key} for everyone who may connect now, the one-time code included until it runs out."""
    key, code = _person_key(), state["pairing"]
    if not key or not state["on"]:
        return {}
    found = {PHONE + phone["id"]: derived(key, "device key", phone["id"]) for phone in state["devices"]}
    if code and time.time() < code["expires"]:
        found[CODE + code["id"]] = derived(key, "pairing secret", code["id"], code["expires"])
    return found


def as_text(raw):
    """Bytes the way the protocol writes them: base64url without padding."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# ---------------------------------------------------------------- the one-time code

def open_code(port=None):
    """Turn Phone link on and let one phone pair in the next 10 minutes; the person agreed. Returns the code's id. It takes
    the place of one that is still open. The first time this computer's certificate is made: nobody has to wait for that,
    and whoever turns Phone link off meanwhile has the last word."""
    code = {"id": secrets.token_hex(8), "expires": int(time.time()) + CODE_SECONDS, "used": False}

    def begin(state):
        state.update(on=bool(certificate()), pairing=code, port=port or state["port"])
        return state["on"]

    def finish(state):
        if state["pairing"] != code:
            raise ValueError("Phone link was turned off, or another code took the place of this one, just now")
        store.write_text(file_path(CERTIFICATE), made, lasting=True)
        state["on"] = True
    if not change(begin):
        made = phone_certificate.make()
        change(finish)
    store.add_history("phone", action="code_opened")
    return code["id"]


def use_code(code_id):
    """The first connection that proves the code uses it up. Returns "ok"; "used" for any later one; "over" for a code that is
    closed or ran out."""
    def act(state):
        code = state["pairing"]
        if not state["on"] or not code or code["id"] != code_id:       # (load() leaves out one that ran out)
            return "over"
        if code["used"]:
            return "used"
        code["used"] = True
        return "ok"
    return change(act)


def close_code(code_id, unused_only=False):
    """End this code; a newer one stays. `unused_only`: one that a phone is using right now stays too."""
    def act(state):
        code = state["pairing"]
        if code and code["id"] == code_id and not (unused_only and code["used"]):
            state["pairing"] = None
    if os.path.lexists(file_path()):
        change(act)


# ---------------------------------------------------------------- phones

def add_phone(code_id, name):
    """Pair the phone that used this code. Returns its {"id", "name", "paired", "key"}; None when 16 are paired already, or
    the code was closed or Phone link turned off meanwhile."""
    phone = {"id": secrets.token_hex(16), "name": phone_name(name), "paired": store.now_text()}

    def act(state):
        code = state["pairing"]
        if state["on"] and code and code["id"] == code_id and code["used"] and len(state["devices"]) < MOST_PHONES:
            state["devices"].append(phone)
            return True
    if change(act):
        store.add_history("phone", action="paired", phone=phone["id"][:8])
        return dict(phone, key=derived(_person_key(), "device key", phone["id"]))


def phone_name(name):
    """A phone's own name, fit to show."""
    return store.clean_name(name if isinstance(name, str) and name.strip() else "phone", 40)


def forget(phone_id):
    """This phone can't connect any more; a connection it has now ends within seconds. With the last one a used code goes too,
    so that nothing stays open for nobody."""
    def act(state):
        state["devices"] = [phone for phone in state["devices"] if phone["id"] != phone_id]
        if not state["devices"] and state["pairing"] and state["pairing"]["used"]:
            state["pairing"] = None
    if any(phone["id"] == phone_id for phone in load()["devices"]):
        change(act)
        store.add_history("phone", action="forgotten", phone=phone_id[:8])


def turn(on):
    """Phone link on, for which the person agreed, or off, which ends a code too. The paired phones are kept."""
    if on or os.path.lexists(file_path()):
        change(lambda state: state.update(on=on, pairing=state["pairing"] if on else None))
        store.add_history("phone", action="on" if on else "off")


def seen():
    """{phone's id: when it last asked something}"""
    found = store.read_json(file_path("phones_seen.json"))
    return found if isinstance(found, dict) else {}


def note_seen(phone_id):
    """Remember that this phone was here, once a minute at most."""
    before = seen()
    if (store.seconds_since(before.get(phone_id)) or 1e9) > 60:
        with contextlib.suppress(OSError, board.BoardError):       # a full disk, or a file in use, ends no connection
            paired = [phone["id"] for phone in load()["devices"]]
            after = dict({name: when for name, when in before.items() if name in paired}, **{phone_id: store.now_text()})
            store.write_json(file_path("phones_seen.json"), after)
