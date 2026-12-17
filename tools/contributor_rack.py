"""Draw the contributor rack for the README from contributors.json.

Each contributor gets one 1U faceplate in a server rack, in the order they were added, with an open slot at the bottom
for whoever is next. Standard library only.

    python tools/contributor_rack.py          writes assets/contributor-rack.svg and the README list
"""
import json
import pathlib
import re
from xml.sax.saxutils import escape

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "contributors.json"
OUT = ROOT / "assets" / "contributor-rack.svg"
README = ROOT / "README.md"

# The Studio Lock logo's colors: ink, amber, teal, coral, paper.
INK, AMBER, TEAL, CORAL, PAPER = "#13232B", "#F2B230", "#2BB3A9", "#F07B5A", "#F4F2EF"
LEDS = [AMBER, TEAL, CORAL]
KINDS = {"code": "CODE", "bugs": "BUG HUNT", "idea": "IDEA", "docs": "DOCS", "test": "TESTING", "design": "DESIGN"}
SANS = "Avenir Next, Segoe UI, Helvetica Neue, Arial, sans-serif"
MONO = "SFMono-Regular, Consolas, Menlo, monospace"

W, UNIT, GAP, TOP, SIDE = 880, 64, 10, 74, 44
MAX_FOR = 52   # longest "for" line that fits beside the tag


def screw(x, y):
    return ('<circle cx="%d" cy="%d" r="5" fill="#0B171C" stroke="#3E5660" stroke-width="1.2"/>'
            '<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#5F7A84" stroke-width="1.4"/>'
            % (x, y, x - 3, y - 3, x + 3, y + 3))


def ears(y, h):
    left, right = SIDE + 4, W - SIDE - 4
    out = []
    for x in (left + 14, right - 14):
        out.append(screw(x, y + 18))
        out.append(screw(x, y + h - 18))
    return "".join(out)


def vents(x, y):
    return "".join('<rect x="%d" y="%d" width="4" height="22" rx="2" fill="#0B171C" opacity="0.9"/>' % (x + i * 9, y)
                   for i in range(5))


def plate(i, c):
    y = TOP + i * (UNIT + GAP)
    led = LEDS[i % len(LEDS)]
    tag = KINDS.get(c.get("kind", ""), c.get("kind", "").upper()[:10] or "HELP")
    note = c["for"] if len(c["for"]) <= MAX_FOR else c["for"][:MAX_FOR - 3].rstrip() + "..."
    tag_w = 14 + 8 * len(tag)
    x0, x1 = SIDE + 4, W - SIDE - 4
    return "".join([
        '<g>',
        '<rect x="%d" y="%d" width="%d" height="%d" rx="5" fill="url(#plate)" stroke="#3A525C" stroke-width="1"/>'
        % (x0, y, x1 - x0, UNIT),
        '<rect x="%d" y="%d" width="%d" height="1" fill="#FFFFFF" opacity="0.08"/>' % (x0 + 2, y + 1, x1 - x0 - 4),
        ears(y, UNIT),
        '<circle cx="%d" cy="%d" r="5" fill="%s"/>' % (x0 + 52, y + UNIT / 2, led),
        '<circle cx="%d" cy="%d" r="10" fill="%s" opacity="0.18"/>' % (x0 + 52, y + UNIT / 2, led),
        '<text x="%d" y="%d" font-family="%s" font-size="12" fill="#7F99A3" letter-spacing="1">U%02d</text>'
        % (x0 + 70, y + UNIT / 2 + 4, MONO, i + 1),
        '<text x="%d" y="%d" font-family="%s" font-size="19" font-weight="700" fill="%s">%s</text>'
        % (x0 + 112, y + 28, SANS, PAPER, escape(c["name"])),
        '<text x="%d" y="%d" font-family="%s" font-size="12" fill="#8FA7B0">%s</text>'
        % (x0 + 112, y + 47, MONO, escape(c.get("handle", ""))),
        '<text x="%d" y="%d" font-family="%s" font-size="14" fill="#C9D4D8" text-anchor="end">%s</text>'
        % (x1 - 102 - tag_w, y + UNIT / 2 + 5, SANS, escape(note)),
        '<rect x="%d" y="%d" width="%d" height="22" rx="4" fill="none" stroke="%s" stroke-width="1.3"/>'
        % (x1 - 88 - tag_w, y + UNIT / 2 - 11, tag_w, led),
        '<text x="%d" y="%d" font-family="%s" font-size="11" font-weight="700" fill="%s" text-anchor="middle" '
        'letter-spacing="1">%s</text>' % (x1 - 88 - tag_w / 2, y + UNIT / 2 + 4, MONO, led, escape(tag)),
        vents(x1 - 78, y + UNIT / 2 - 11),
        '</g>'])


def open_slot(i):
    y = TOP + i * (UNIT + GAP)
    x0, x1 = SIDE + 4, W - SIDE - 4
    return "".join([
        '<rect x="%d" y="%d" width="%d" height="%d" rx="5" fill="#0E1C22" stroke="#4A6570" stroke-width="1.3" '
        'stroke-dasharray="6 6"/>' % (x0, y, x1 - x0, UNIT),
        ears(y, UNIT),
        '<circle cx="%d" cy="%d" r="5" fill="none" stroke="#4A6570" stroke-width="1.5"/>' % (x0 + 52, y + UNIT / 2),
        '<text x="%d" y="%d" font-family="%s" font-size="12" fill="#5F7A84" letter-spacing="1">U%02d</text>'
        % (x0 + 70, y + UNIT / 2 + 4, MONO, i + 1),
        '<text x="%d" y="%d" font-family="%s" font-size="19" font-weight="700" fill="#8FA7B0">Open slot</text>'
        % (x0 + 112, y + 28, SANS),
        '<text x="%d" y="%d" font-family="%s" font-size="12" fill="#5F7A84">your name here</text>'
        % (x0 + 112, y + 47, MONO),
        '<text x="%d" y="%d" font-family="%s" font-size="14" fill="#8FA7B0" text-anchor="end">'
        'A fix, a bug report or an idea gets you in</text>' % (x1 - 40, y + UNIT / 2 + 5, SANS),
    ])


def svg(people):
    rows = len(people) + 1
    h = TOP + rows * (UNIT + GAP) + 26
    rail = "".join('<rect x="%d" y="%d" width="6" height="4" rx="1" fill="#0B171C"/>' % (x, y)
                   for y in range(TOP, h - 30, 14) for x in (SIDE - 26, W - SIDE + 20))
    names = ", ".join(p["name"] for p in people)
    return "\n".join([
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" role="img" '
        'aria-label="Studio Lock contributor rack: %s">' % (W, h, W, escape(names)),
        '<title>Studio Lock contributors: %s</title>' % escape(names),
        '<defs><linearGradient id="plate" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="#2A424C"/><stop offset="1" stop-color="#1C3039"/></linearGradient>'
        '<linearGradient id="rack" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#17282F"/><stop offset="0.5" stop-color="%s"/>'
        '<stop offset="1" stop-color="#17282F"/></linearGradient></defs>' % INK,
        '<rect width="%d" height="%d" rx="16" fill="url(#rack)"/>' % (W, h),
        '<rect x="%d" y="%d" width="18" height="%d" rx="3" fill="#22363F"/>' % (SIDE - 32, TOP - 10, h - TOP - 6),
        '<rect x="%d" y="%d" width="18" height="%d" rx="3" fill="#22363F"/>' % (W - SIDE + 14, TOP - 10, h - TOP - 6),
        rail,
        '<rect x="28" y="22" width="22" height="5" rx="2.5" fill="%s"/>' % AMBER,
        '<rect x="28" y="31" width="15" height="5" rx="2.5" fill="%s"/>' % TEAL,
        '<rect x="28" y="40" width="19" height="5" rx="2.5" fill="%s"/>' % CORAL,
        '<rect x="54" y="19" width="5" height="29" rx="2.5" fill="%s"/>' % PAPER,
        '<text x="72" y="40" font-family="%s" font-size="16" font-weight="700" fill="%s" letter-spacing="3">'
        'CONTRIBUTOR RACK</text>' % (MONO, PAPER),
        '<text x="%d" y="40" font-family="%s" font-size="12" fill="#7F99A3" text-anchor="end" letter-spacing="1">'
        '%d IN SERVICE  /  1 OPEN</text>' % (W - 30, MONO, len(people)),
        "".join(plate(i, p) for i, p in enumerate(people)),
        open_slot(len(people)),
        '</svg>', ''])


def readme_list(people):
    return " · ".join("[%s](%s)" % (p["name"], p["link"]) if p.get("link") else p["name"] for p in people)


def main():
    people = json.loads(DATA.read_text(encoding="utf-8"))["contributors"]
    for p in people:
        if re.search("[\u2013\u2014]", json.dumps(p, ensure_ascii=False)):
            raise SystemExit("No em or en dashes, please: %s" % p["name"])
        if len(p["for"]) > MAX_FOR:
            print("Note: shortened on the plate: %s" % p["for"])
    OUT.write_text(svg(people), encoding="utf-8")
    text = README.read_text(encoding="utf-8")
    new = re.sub(r"(<!-- rack:names -->).*?(<!-- /rack:names -->)",
                 lambda m: m.group(1) + readme_list(people) + m.group(2), text, flags=re.S)
    if new != text:
        README.write_text(new, encoding="utf-8")
    print("Rack: %d contributors, written to %s" % (len(people), OUT.relative_to(ROOT)))


if __name__ == "__main__":
    main()
