"""The B7 studio PC's own words and places, loaded only there: when versions/current.txt says "studio_pc" on its second line.

Every app there calls one shared file with the words of its first kit: `--for pc|phone`, `owner using|paused|normal`,
`waits`, `version`, a command without "--". Here they become Studio Lock's own. The board, the history and the person's
switch stay where every version before kept them, so a version can be changed, or changed back, while jobs run.
"""
import os
import sys

FOLDER = r"C:\B7Dev"
WITH_VALUE = {"--job", "--minutes", "--wait", "--type", "--cpu", "--mem", "--pid", "--hold", "--outcome", "--hours", "--days",
              "--why", "--owner", "--config", "--out", "--format", "--by", "--priority", "--gpu-mem", "--estimate"}


def set_places():
    """Fill in the places nobody has set. Their names go in STUDIO_LOCK_PLACED: jobs don't inherit them."""
    folder = os.environ.get("STUDIO_DIR") or FOLDER
    places = {"STUDIO_LOCK_HOME": os.path.join(folder, "studio-lock-4"),
              "STUDIO_LOCK_BOARD": os.environ.get("STUDIO_BOARD") or os.path.join(folder, "studio_board.json"),
              "STUDIO_LOCK_HISTORY": os.environ.get("STUDIO_HISTORY") or os.path.join(folder, "studio_history.jsonl"),
              "STUDIO_LOCK_OWNER_FILE": os.environ.get("STUDIO_OWNER") or os.path.join(folder, "studio_owner.json"),
              "STUDIO_LOCK_OWNER": os.environ.get("STUDIO_APP") or "B7 BASE"}
    missing = [name for name in places if not os.environ.get(name)]
    os.environ.update({name: places[name] for name in missing})
    before = os.environ.get("STUDIO_LOCK_PLACED", "").split()
    os.environ["STUDIO_LOCK_PLACED"] = " ".join(sorted(set(before + missing)))


def translate(words):
    """The kit's command line in Studio Lock's own words. One that has none of the kit's words comes back as it was."""
    cut = words.index("--") if "--" in words else len(words)
    own, command = words[:cut], words[cut:]
    thing, own = _take_for(own)
    at = next((place for place, word in enumerate(own) if not word.startswith("-") and
               (place == 0 or own[place - 1] not in WITH_VALUE)), None)
    if at is None:
        return own + command
    name, rest = own[at], own[at + 1:]
    name = {"owner": "mode", "waits": "history"}.get(name, name)
    if name == "version":
        return ["--version"]
    if name == "run" and not command:
        rest, command = _split_run(rest)
    if name in ("run", "start", "claim") and thing == "phone":
        rest = ["phone"] + rest
    if name == "status" and thing == "phone":
        return own[:at] + ["phone-status"]
    if name in ("down", "up") and not _plain(rest):
        return own[:at] + ["note-" + name, thing or "pc"] + rest
    if name == "release" and thing:                     # the kit's claims of the PC and of the phone were two lists
        rest += ["--thing", "phone"] if thing == "phone" else ["--not-thing", "phone"]
    return own[:at] + [name] + rest + command


def _take_for(words):
    """(what --for says, or None; the words without it)."""
    thing, left, words = None, [], list(words)
    while words:
        word = words.pop(0)
        if word == "--for" and words:
            thing = words.pop(0)
        elif word.startswith("--for="):
            thing = word[6:]
        else:
            left.append(word)
    if thing not in (None, "pc", "phone"):
        print("studio_lock: --for takes pc or phone, not %r" % thing, file=sys.stderr)
        raise SystemExit(2)
    return thing, left


def _split_run(words):
    """The kit took a command without "--" too: it begins at the first word that is no option of Studio Lock's."""
    place = 0
    while place < len(words):
        if words[place] in WITH_VALUE:
            place += 2
        elif words[place].startswith("-"):
            place += 1
        else:
            return words[:place], ["--"] + words[place:]
    return words, []


def _plain(words):
    return [word for place, word in enumerate(words) if not word.startswith("-") and
            (place == 0 or words[place - 1] not in WITH_VALUE)]
