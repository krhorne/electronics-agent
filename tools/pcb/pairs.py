"""USB and Ethernet pairs on a routed board against their limits: used by tools.pcb.route_review, no other library needed.

Which nets are a pair: names that differ only in P/N, P/M or +/-, after "_", D, TX or RX, with a number or a suffix behind it or not:
USB_D_P/_N, USB_DP/DM, ETH_TXP/TXN, MDI0+/-, USB_DP_C/USB_DN_C, KiCad's own Net-(U3-D+). Which of them are USB or Ethernet: by name (USB, KIND).

Limits, and where they come from (read 2026-12-26):
  TI SPRAAR7J "High-Speed Interface Layout Guidelines", tables A-1 and A-2 (p16): USB 2.0 90 ohm (81 to 99), 50 mil (1.27 mm) between the two
  lines, 4 vias in each line, no stubs, 12000 mil long, 30 mil to other lines; USB 3 90 ohm (83.7 to 96.3), 5 mil, 2 vias, 3500 mil.
  TI SNLA387 "Ethernet PHY PCB Design Layout Checklist" (p2, 3): 100 ohm +-10 %, 50 mil at 10 and 100 Mbit, 20 mil at 1 Gbit, 2000 mil long, vias and
  stubs as few as possible, ground beside the pair at least 3 trace widths away, 30 mil between pairs. TI's DP83826 data sheet (SNLS647, section Signal
  Traces) wants no vias at all.
  OUR OWN choice, stricter or not in a source: 1 mm instead of 1.27 mm; CALM: pieces shorter than 5 mm (at the pins) do not count for impedance, for the
  distance to other lines and for running apart.
A chip's own data sheet goes before these. Limits of the lines from processor to network chip (RMII): docs/engineering-standards.md; not checked here.

Impedance: the field across the pair is solved on a grid, with the layers, thicknesses and epsilon_r of the board file, solder mask included. Within about
2 % of exact formulas (tests/test_pairs.py). The factory's etching and glass add more: order controlled impedance, and take the layers from the factory."""
import math
import re

CALM = 5.0                                                          # mm, see above
MIL = 0.0254
LIMITS = {
    "USB 2.0": dict(difference=1.0, ohm=(81, 99), vias=4, length=12000 * MIL, other=30 * MIL, source="TI SPRAAR7J"),
    "USB 3": dict(difference=5 * MIL, ohm=(83.7, 96.3), vias=2, length=3500 * MIL, other=30 * MIL, source="TI SPRAAR7J"),
    "Ethernet 100 Mbit": dict(difference=1.0, ohm=(90, 110), vias=0, length=2000 * MIL, other=30 * MIL, beside=3, source="TI SNLA387, SNLS647"),
    "Ethernet 1 Gbit": dict(difference=20 * MIL, ohm=(90, 110), vias=0, length=2000 * MIL, other=30 * MIL, beside=3, source="TI SNLA387, SNLS647"),
}
SERIES = re.compile(r"(R|RN|C|L|FB|CM|FL)\d+")                       # parts that a pair goes through without ending there
DATA = re.compile(r"(.*_|.*USB|)(D|HSD|FSD|TX|RX|TD|RD|TXD|RXD|TRD|TRX|MDI|SSTX|SSRX|BI_D[A-D])_?\d?_?", re.I)      # a data line, not RESET_N
KIND = re.compile(r".*(ETH|ENET|MDI|PHY|LAN|RJ45|BI_D[A-D]).*|(.*_)?(TX|RX|TD|RD|TRD|TRX)_?\d?_?", re.I)
NOT = re.compile(r".*(RS_?4|RS_?2|CAN|LVDS|PCIE|SATA|HDMI|UART|SFP|MII).*", re.I)


# ---- names ----
def core(net):
    """The name without the sheet path; of KiCad's own Net-(U3-D+) the pin's name."""
    name = net.rsplit("/", 1)[-1]
    m = re.fullmatch(r"Net-\([^-()]+-(.+)\)", name)
    return m[1] if m else name


def polarity(name):
    """Every way to read a name as one line of a pair: (stem, letter, rest)."""
    for i, c in enumerate(name):
        if (c in "+-" or c in "PNMpnm" and re.search(r"(_|D|TX|RX)\d?$", name[:i], re.I)) and re.fullmatch(r"(_?\d+)?(_\w+)?", name[i + 1:]):
            yield name[:i], c, name[i + 1:]


def partner(net, nets):
    """The other line of a pair, if this net is the plus line."""
    name = core(net)
    at = net.rfind(name)
    for stem, c, rest in polarity(name):
        for other in {"P": "NM", "p": "nm", "+": "-"}.get(c, ""):
            mate = net[:at] + stem + other + rest + net[at + len(name):]
            if mate in nets:
                return mate


def kind(net, usb=None, ethernet=None, gigabit=False):
    """USB, Ethernet or None, by the name of the plus or minus line. usb and ethernet are patterns that take the place of the built-in ones."""
    name, fast = core(net), "Ethernet 1 Gbit" if gigabit else "Ethernet 100 Mbit"
    if usb and re.fullmatch(usb, name):
        return "USB 2.0"
    if ethernet and re.fullmatch(ethernet, name):
        return fast
    for stem, c, _ in polarity(name):
        if not usb and re.search(r"SS_?[TR]X", stem, re.I):
            return "USB 3"
        if not usb and ("USB" in stem.upper() or stem.upper() in ("D", "D_") or c in "Mm" and stem.upper().endswith("D")):
            return "USB 2.0"
        if not ethernet and KIND.fullmatch(stem) and not NOT.fullmatch(stem):
            return fast


def half(net, nets):
    """True if the name is one line of a data pair, but no net has the other name."""
    if partner(net, nets) or any(partner(n, nets) == net for n in nets):
        return False
    return any(DATA.fullmatch(stem) for stem, _, _ in polarity(core(net)))


# ---- impedance ----
def steps(a, b, fine, grow=1.45):
    """Points from a to b, close together at both ends."""
    left, size = [0.0], fine
    while left[-1] + size < (b - a) / 2:
        left.append(left[-1] + size)
        size *= grow
    if (b - a) / 2 - left[-1] < size / grow / 2 and len(left) > 1:
        left.pop()
    return [a + x for x in left] + [(a + b) / 2] + [b - x for x in reversed(left)]


def grid(marks, fine):
    marks = sorted(set(round(m, 7) for m in marks))
    out = [marks[0]]
    for a, b in zip(marks, marks[1:]):
        out += steps(a, b, min(fine, (b - a) / 3))[1:]
    return out


def capacitance(xs, ys, eps, fixed):
    """Of everything at 1 V against everything at 0 V, in units of epsilon_0. eps(x, y) of each cell, fixed(x, y) -> 1, 0 or None at each point."""
    if len(xs) > len(ys):
        return capacitance(ys, xs, lambda x, y: eps(y, x), lambda x, y: fixed(y, x))
    nx, ny = len(xs), len(ys)
    cell = [[eps((xs[i] + xs[i + 1]) / 2, (ys[j] + ys[j + 1]) / 2) for i in range(nx - 1)] for j in range(ny - 1)]
    links = []                                                      # (point, point, value) of a net of capacitors
    for j in range(ny):
        for i in range(nx):
            here = j * nx + i
            if i + 1 < nx:
                links.append((here, here + 1, sum(cell[k][i] * (ys[k + 1] - ys[k]) / 2 for k in (j - 1, j) if 0 <= k < ny - 1) / (xs[i + 1] - xs[i])))
            if j + 1 < ny:
                links.append((here, here + nx, sum(cell[j][k] * (xs[k + 1] - xs[k]) / 2 for k in (i - 1, i) if 0 <= k < nx - 1) / (ys[j + 1] - ys[j])))
    volts = [fixed(x, y) for y in ys for x in xs]
    number, free = {}, []
    for q, v in enumerate(volts):
        if v is None:
            number[q] = len(free)
            free.append(q)
    rows, right = [[0.0] * (nx + 1) for _ in free], [0.0] * len(free)
    for a, b, c in links:
        for p, q in ((a, b), (b, a)):
            if p in number:
                rows[number[p]][0] += c
                if q not in number:
                    right[number[p]] += c * volts[q]
        if a in number and b in number:
            rows[number[a]][number[b] - number[a]] -= c
    n = len(free)                                                   # symmetric, narrow band: plain elimination
    for i in range(n):
        row = rows[i]
        for k in range(1, min(nx + 1, n - i)):
            if row[k]:
                f = row[k] / row[0]
                below = rows[i + k]
                below[:nx + 1 - k] = [u - f * v for u, v in zip(below, row[k:])]
                right[i + k] -= f * right[i]
    for i in range(n - 1, -1, -1):
        row = rows[i]
        right[i] = (right[i] - sum(row[k] * right[i + k] for k in range(1, min(nx + 1, n - i)))) / row[0]
    for q, i in number.items():
        volts[q] = right[i]
    return sum(c * (volts[a] - volts[b]) ** 2 for a, b, c in links)


def impedance(stack, layer, width, gap, planes, beside=None):
    """Ohm between the two lines. stack: [dict(name, type "copper", "mask" or "dielectric", mm, er)] from top to bottom; planes: the copper layers
    beside it that are filled there; beside: distance to an area on the pair's own layer, in mm."""
    names = [r["name"] for r in stack]
    if names.index(layer) > len(stack) / 2:                         # seen from the nearer side
        stack, names = stack[::-1], names[::-1]
    at = names.index(layer)
    top = max([i for i in range(at) if names[i] in planes], default=None)
    bottom = min([i for i in range(at + 1, len(stack)) if names[i] in planes], default=None)
    if top is None and bottom is None:
        return None
    er = [r["er"] or (3.5 if r["type"] == "mask" else None) for r in stack]
    for i, r in enumerate(stack):                                   # copper that is not there: filled by the layer beside it
        if r["type"] == "copper":
            er[i] = next((er[k] for k in (i - 1, i + 1) if 0 <= k < len(stack) and stack[k]["type"] == "dielectric" and er[k]), None)
    if any(e is None for e in er) or not all(r["mm"] for r in stack):
        return None
    outer = all(r["type"] != "dielectric" for r in stack[:at])      # nothing but solder mask above it
    mask = sum(r["mm"] for r in stack[:at]) if outer else 0
    thick = stack[at]["mm"]
    near = min(sum(r["mm"] for r in (stack[at + 1:bottom] if bottom is not None else stack[top + 1:at])), 1.0)
    room = 6 * max(near, gap, width)
    # y = 0 at the lower face of the pair, upwards
    slabs, y = [], 0.0
    for i in range(at + 1, bottom if bottom is not None else len(stack)):
        slabs.append((y - stack[i]["mm"], y, er[i]))
        y -= stack[i]["mm"]
    low = y if bottom is not None else y - room
    y = thick
    if not outer:
        slabs.append((0, thick, er[at]))
        for i in range(at - 1, top if top is not None else -1, -1):
            slabs.append((y, y + stack[i]["mm"], er[i]))
            y += stack[i]["mm"]
    high = y if top is not None else y + room
    a, b = gap / 2, gap / 2 + width
    wall = b + beside if beside else None
    end = wall + .05 if wall and wall < b + room else b + room

    def eps(x, y):
        if outer and y > 0:
            coat = er[at - 1] if at else 1
            if y < mask or y < thick + mask and a - mask < x < b + mask or wall and x > wall - mask and y < thick + mask:
                return coat
            return 1
        return next((e for lo, hi, e in slabs if lo < y < hi), 1)

    def fixed(x, y):
        if -1e-6 <= y <= thick + 1e-6 and a - 1e-6 <= x <= b + 1e-6:
            return 1
        if x < 1e-9 or bottom is not None and y < low + 1e-9 or top is not None and y > high - 1e-9:
            return 0                                                # x = 0: exactly between plus and minus
        return 0 if wall and x > wall - 1e-6 and -1e-6 <= y <= thick + 1e-6 else None
    xs = [0, a, b, end] + ([wall] if wall and wall < end else [])
    ys = [low, 0, thick, high] + [v for lo, hi, _ in slabs for v in (lo, hi) if low < v < high] + ([thick + mask] if mask else [])
    fine = min(thick, width, gap) / 5
    xs, ys = grid(xs, fine), grid(ys, fine)
    return round(2 * 376.73 / math.sqrt(capacitance(xs, ys, eps, fixed) * capacitance(xs, ys, lambda x, y: 1, fixed)), 1)


# ---- one pair ----
def from_line(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
    return math.dist(p, (a[0] + t * dx, a[1] + t * dy))


def middle(values):
    return sorted(values)[len(values) // 2]


def judge(sort, plus, minus, stack):
    """plus, minus: dict(net, mm, vias, points, lines, forks) from the board. points: every quarter of a millimetre dict(layer, at, step, width;
    planes: neighbouring layers with a filled area there; ground: is one of them ground; hole: at a via or pin, where areas keep clear; beside: mm to an
    area on its own layer; other: [mm, net] of the nearest other line), lines: (layer, a, b, width). Returns the facts and what breaks a limit."""
    limit, problems = LIMITS[sort], []
    say = problems.append
    difference = round(abs(plus["mm"] - minus["mm"]), 2)
    if difference > limit["difference"] + 1e-6:
        say(f"length differs by {difference} mm, at most {limit['difference']:.3g}")
    if max(plus["vias"], minus["vias"]) > limit["vias"]:
        say(f"{plus['vias']} and {minus['vias']} vias, at most {limit['vias']} in each line")
    elif plus["vias"] != minus["vias"]:
        say(f"{plus['vias']} and {minus['vias']} vias: should be the same in both lines")
    for q in (plus, minus):
        for x, y in q["forks"][:3]:
            say(f"{core(q['net'])} branches at ({x}, {y}): a stub, unless both ways are needed")

    groups, gaps, apart = {}, [], 0
    for q in plus["points"]:
        d = min((from_line(q["at"], a, b) - (q["width"] + w) / 2 for layer, a, b, w in minus["lines"] if layer == q["layer"]), default=None)
        q["gap"] = d
        if d is not None:
            gaps.append(d)
    usual = middle(gaps) if gaps else None
    for q in plus["points"]:
        if q["gap"] is None or q["gap"] > 1.5 * usual:
            apart += q["step"]
        elif not q["hole"]:
            groups.setdefault((q["layer"], q["width"], tuple(q["planes"])), []).append(q)
    if apart > CALM:
        say(f"the lines run apart for {apart:.1f} mm" + (f" (usual gap {usual:.2f} mm)" if gaps else ": never beside each other on one layer"))
    widths = sorted({q["width"] for q in plus["points"]} ^ {q["width"] for q in minus["points"]})
    if widths:
        say(f"only one of the two lines has a piece {' and '.join(f'{w:g}' for w in widths)} mm wide")

    pieces = []
    for (layer, width, planes), qs in groups.items():
        close = [q["beside"] for q in qs]
        beside = middle(close) if None not in close else None
        piece = dict(layer=layer, mm=round(sum(q["step"] for q in qs), 1), width_mm=width, gap_mm=round(middle([q["gap"] for q in qs]), 3), planes=list(planes), beside_mm=beside, ohm=None)
        if stack and planes and piece["gap_mm"] > 0 and piece["mm"] >= CALM:
            piece["ohm"] = impedance(stack, layer, width, piece["gap_mm"], planes, beside)
            low, high = limit["ohm"]
            if piece["ohm"] and not low <= piece["ohm"] <= high:
                say(f"{piece['ohm']:.0f} ohm on {layer} over {piece['mm']} mm (trace {width:g}, gap {piece['gap_mm']:g} mm), allowed {low:g} to {high:g}")
        pieces.append(piece)
    long = [p for p in pieces if p["mm"] >= CALM and p["planes"]]
    if any(p["ohm"] is None for p in long):
        say("impedance NOT checked: the board file lacks the layers' thickness or epsilon_r")

    for q in (plus, minus):
        bare = [p for p in q["points"] if not p["ground"] and not p["hole"]]
        if sum(p["step"] for p in bare) >= .5:
            say(f"{core(q['net'])}: no ground under {sum(p['step'] for p in bare):.1f} mm, first at {bare[0]['layer']} ({bare[0]['at'][0]}, {bare[0]['at'][1]})" + (f"; the area on {bare[0]['planes'][0]} there is not ground" if bare[0]["planes"] else ""))
    for q in (plus, minus):
        near = [p for p in q["points"] if p["other"] and p["other"][0] < limit["other"]]
        if sum(p["step"] for p in near) > CALM:
            worst = min(near, key=lambda p: p["other"][0])
            say(f"{core(q['net'])}: {sum(p['step'] for p in near):.1f} mm closer than {limit['other']:.2f} mm to {', '.join(sorted({core(p['other'][1]) for p in near})[:3])}, nearest {worst['other'][0]} mm at ({worst['at'][0]}, {worst['at'][1]})")
        if limit.get("beside"):
            near = [p for p in q["points"] if p["beside"] is not None and p["beside"] < limit["beside"] * p["width"] - 1e-3]
            if sum(p["step"] for p in near) > CALM:
                say(f"{core(q['net'])}: ground on its own layer is closer than {limit['beside']} trace widths for {sum(p['step'] for p in near):.1f} mm, nearest {min(p['beside'] for p in near)} mm")
    return dict(kind=sort, nets=[plus["net"], minus["net"]], mm=[plus["mm"], minus["mm"]], difference_mm=difference, vias=[plus["vias"], minus["vias"]], apart_mm=round(apart, 1), pieces=pieces, limits=limit, problems=problems)


def in_a_row(pairs, pads):
    """Pairs that are one line cut by a series part (resistor, choke, capacitor): their differences and lengths add up. pads: {net: ["R5.1", ...]}."""
    parts = lambda net: {q.split(".")[0] for q in pads.get(net, ()) if SERIES.fullmatch(q.split(".")[0])}  # noqa: E731
    left = list(pairs)
    while left:
        row, todo = [], [(left.pop(0), 1)]
        while todo:
            q, sign = todo.pop()
            row.append((q, sign))
            for o in list(left):
                for turn, (x, y) in ((1, o["nets"]), (-1, o["nets"][::-1])):
                    if parts(q["nets"][0]) & parts(x) and parts(q["nets"][1]) & parts(y):
                        left.remove(o)
                        todo.append((o, sign * turn))
                        break
        if len(row) < 2:
            continue
        limit = row[0][0]["limits"]
        total = round(abs(sum(s * (q["mm"][0] - q["mm"][1]) for q, s in row)), 2)
        names = " + ".join(core(q["nets"][0]) for q, _ in row)
        if total > limit["difference"] + 1e-6 and max(q["difference_mm"] for q, _ in row) <= limit["difference"] + 1e-6:
            row[0][0]["problems"].append(f"with its series parts ({names}) the length differs by {total} mm, at most {limit['difference']:.3g}")
        for q, _ in row:
            q["in_a_row"] = dict(nets=names, difference_mm=total, mm=round(sum(max(o["mm"]) for o, _ in row), 1))
    for q in pairs:
        long = q.get("in_a_row", {}).get("mm", max(q["mm"]))
        if long > q["limits"]["length"]:
            q["problems"].append(f"{long:.0f} mm long, at most {q['limits']['length']:.0f}")
