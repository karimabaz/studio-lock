"""A small QR code maker (ISO/IEC 18004): bytes, error correction level M, versions 1 to 20. That is as much as a pairing
link ever needs. A code is a list of rows, True for a dark square, without the light border around it."""
import functools
import itertools
import os
import sys

_BLOCKS = (     # for each version: error correction bytes in a block, then how many blocks with how many data bytes
    (10, 1, 16), (16, 1, 28), (26, 1, 44), (18, 2, 32), (24, 2, 43), (16, 4, 27), (18, 4, 31), (22, 2, 38, 2, 39),
    (22, 3, 36, 2, 37), (26, 4, 43, 1, 44), (30, 1, 50, 4, 51), (22, 6, 36, 2, 37), (22, 8, 37, 1, 38), (24, 4, 40, 5, 41),
    (24, 5, 41, 5, 42), (28, 7, 45, 3, 46), (28, 10, 46, 1, 47), (26, 9, 43, 4, 44), (26, 3, 44, 11, 45),
    (26, 3, 41, 13, 42))
_MASKS = (lambda y, x: (x + y) % 2, lambda y, x: y % 2, lambda y, x: x % 3, lambda y, x: (x + y) % 3,
          lambda y, x: (x // 3 + y // 2) % 2, lambda y, x: x * y % 2 + x * y % 3,
          lambda y, x: (x * y % 2 + x * y % 3) % 2, lambda y, x: ((x + y) % 2 + x * y % 3) % 2)     # a 0 turns the square over
_BORDER = 4


def code(data, mask=None):
    """The QR code for these bytes, in the smallest version that holds them; `mask`: 0 to 7, or the one scanners read best."""
    for version, (check, *groups) in enumerate(_BLOCKS, 1):
        sizes = [size for count, size in zip(groups[::2], groups[1::2]) for _ in range(count)]
        if len(data) + (2 if version < 10 else 3) <= sum(sizes):
            break
    else:
        raise ValueError("too long for this QR code")
    rows, fixed = _frame(version)
    _fill(rows, fixed, _with_corrections(_data_bytes(data, version, sum(sizes)), sizes, check))
    choices = [_masked(rows, fixed, number) for number in (range(8) if mask is None else [mask])]
    return min(choices, key=_penalty) if mask is None else choices[0]


# ---------------------------------------------------------------- the bytes

def _data_bytes(data, version, room):
    """What the code says: "bytes follow", how many, the bytes themselves, and filling."""
    bits = "0100" + format(len(data), "08b" if version < 10 else "016b") + "".join(format(byte, "08b") for byte in data)
    bits += "0" * min(4, 8 * room - len(bits))
    bits += "0" * (-len(bits) % 8)
    found = [int(bits[at:at + 8], 2) for at in range(0, len(bits), 8)]
    return found + list(itertools.islice(itertools.cycle((0xEC, 0x11)), room - len(found)))


def _with_corrections(words, sizes, check):
    """The data in blocks, each with its error correction bytes, in the order they are drawn."""
    blocks, at = [], 0
    for size in sizes:
        blocks.append(words[at:at + size])
        at += size
    checks = [_corrections(block, check) for block in blocks]
    return [block[at] for at in range(max(sizes)) for block in blocks if at < len(block)] + \
        [block[at] for at in range(check) for block in checks]


@functools.lru_cache()
def _powers():
    """The powers of 2 in the field QR codes count in, and each number's place among them."""
    powers, value = [], 1
    for _ in range(255):
        powers.append(value)
        value = value << 1 ^ (0x11D if value & 0x80 else 0)
    return powers, {value: place for place, value in enumerate(powers)}


def _times(one, other):
    powers, places = _powers()
    return powers[(places[one] + places[other]) % 255] if one and other else 0


@functools.lru_cache()
def _generator(count):
    """The Reed-Solomon polynomial for this many error correction bytes, highest power first, without its leading 1."""
    found = [1]
    for place in range(count):
        found = [one ^ _times(other, _powers()[0][place]) for one, other in zip(found + [0], [0] + found)]
    return found[1:]


def _corrections(block, count):
    left = [0] * count
    for byte in block:
        first, left = byte ^ left[0], left[1:] + [0]
        left = [one ^ _times(first, other) for one, other in zip(left, _generator(count))]
    return left


# ---------------------------------------------------------------- the drawing

def _frame(version):
    """(the code with only what every code of this version has, which squares that takes)."""
    size = 17 + 4 * version
    rows, fixed = [[False] * size for _ in range(size)], [[False] * size for _ in range(size)]

    def put(x, y, dark):
        if 0 <= x < size and 0 <= y < size:
            rows[y][x], fixed[y][x] = dark, True

    def square(middle_x, middle_y, reach, light):
        for y, x in itertools.product(range(-reach, reach + 1), repeat=2):
            put(middle_x + x, middle_y + y, max(abs(x), abs(y)) not in light)
    for at in range(size):
        put(6, at, at % 2 == 0)
        put(at, 6, at % 2 == 0)
    for x, y in ((3, 3), (size - 4, 3), (3, size - 4)):
        square(x, y, 4, (2, 4))
    count = version // 7 + 2 if version > 1 else 0
    step = (version * 8 + count * 3 + 5) // (count * 4 - 4) * 2 if count else 0
    places = [6] + sorted(size - 7 - step * number for number in range(count - 1)) if count else []
    for x, y in itertools.product(places, repeat=2):
        if (x, y) not in ((6, 6), (6, places[-1]), (places[-1], 6)):
            square(x, y, 2, (1,))
    for x, y, _ in _format_squares(size, 0):
        put(x, y, False)
    if version >= 7:
        bits = version << 12 | _remainder(version, 12, 0x1F25)
        for at in range(18):
            for x, y in ((size - 11 + at % 3, at // 3), (at // 3, size - 11 + at % 3)):
                put(x, y, bool(bits >> at & 1))
    return rows, fixed


def _remainder(value, count, divisor):
    for _ in range(count):
        value = value << 1 ^ (value >> count - 1) * divisor
    return value


def _format_squares(size, mask):
    """(x, y, dark) of the squares that say which mask was used, twice, and of the one that is always dark."""
    bits = (mask << 10 | _remainder(mask, 10, 0x537)) ^ 0x5412
    corner = [(8, at) for at in (0, 1, 2, 3, 4, 5, 7, 8)] + [(at, 8) for at in (7, 5, 4, 3, 2, 1, 0)]
    edges = [(size - 1 - at, 8) for at in range(8)] + [(8, size - 7 + at) for at in range(7)]
    return [(x, y, bool(bits >> at & 1)) for places in (corner, edges) for at, (x, y) in enumerate(places)] + \
        [(8, size - 8, True)]


def _fill(rows, fixed, words):
    """Draw the bytes in the free squares: two columns at a time from the right, up and down by turns."""
    size, bits = len(rows), iter("".join(format(word, "08b") for word in words))
    columns = [right for right in range(size - 1, 6, -2)] + [5, 3, 1]
    for turn, right in enumerate(columns):
        for y in range(size) if turn % 2 else range(size - 1, -1, -1):
            for x in (right, right - 1):
                if not fixed[y][x]:
                    rows[y][x] = next(bits, "0") == "1"


def _masked(rows, fixed, mask):
    turn = _MASKS[mask]
    found = [[dark ^ (not fixed[y][x] and not turn(y, x)) for x, dark in enumerate(row)] for y, row in enumerate(rows)]
    for x, y, dark in _format_squares(len(rows), mask):
        found[y][x] = dark
    return found


def _penalty(rows):
    """How hard this code is to read, as the standard counts it."""
    size = len(rows)
    score = sum(_line_penalty(line) for line in itertools.chain(rows, zip(*rows)))
    for above, below in zip(rows, rows[1:]):
        score += 3 * sum(above[x] == above[x + 1] == below[x] == below[x + 1] for x in range(size - 1))
    return score + 10 * ((abs(20 * sum(map(sum, rows)) - 10 * size * size) - 1) // (size * size))


def _line_penalty(line):
    runs = [(dark, len(list(same))) for dark, same in itertools.groupby(line)]
    score = sum(length - 2 for _, length in runs if length >= 5)
    lengths = [0] * runs[0][0] + [length for _, length in runs] + [0] * runs[-1][0]     # light first and light last
    lengths[0] += len(line)                             # the border
    lengths[-1] += len(line)
    for at in range(0, len(lengths) - 6, 2):            # what looks like a corner's big square
        before, *middle, after = lengths[at:at + 7]
        if middle == [middle[0], middle[0], 3 * middle[0], middle[0], middle[0]] and min(before, after) >= middle[0]:
            score += 40 * ((before >= 4 * middle[0]) + (after >= 4 * middle[0]))
    return score


# ---------------------------------------------------------------- in a terminal

def text(rows, colors=None, encoding=None):
    """The code for a terminal, two rows in a line: black on white where the terminal knows colors, else drawn for a dark one.
    A terminal without block characters gets two signs for each square."""
    size = len(rows) + 2 * _BORDER
    empty, sides = [False] * size, [False] * _BORDER
    full = [empty] * _BORDER + [sides + row + sides for row in rows] + [empty] * (_BORDER + 1)
    if colors is None:
        colors = sys.stdout.isatty() and (os.name != "nt" or _windows_colors())
    lines = []
    for above, below in zip(full[::2], full[1::2]):
        line = "".join(" ▄▀█"[2 * (one == colors) + (other == colors)] for one, other in zip(above, below))
        lines.append("\x1b[30;47m%s\x1b[0m" % line if colors else line)
    try:
        "▄▀█".encode(encoding or getattr(sys.stdout, "encoding", None) or "utf-8")
        return "\n".join(lines)
    except (UnicodeEncodeError, LookupError):
        return "\n".join("".join("##" if dark else "  " for dark in row) for row in full)


def _windows_colors():
    """Have this console obey color codes; False when it doesn't know them."""
    import ctypes
    console, mode = ctypes.windll.kernel32, ctypes.c_ulong()
    out = ctypes.c_void_p(console.GetStdHandle(-11))
    return bool(console.GetConsoleMode(out, ctypes.byref(mode)) and console.SetConsoleMode(out, mode.value | 4))
