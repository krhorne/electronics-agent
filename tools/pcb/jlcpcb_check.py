"""Check finished JLCPCB order files again, from the zip and the two lists only. Shares no calculation with tools.pcb.jlcpcb, which made them.

    python -m tools.pcb.jlcpcb_check <order.json> <order_folder>        writes validation/independent-check.json there

For every line of the placement file it turns JLCPCB's own drawing of the ordered part by the given angle, puts it at the given middle and looks what
lies under each pin: an opening for solder paste in the finished Gerber, a pad of the same part on the board, and that pad's net against the schematic.
For chips it goes by the NAME of JLCPCB's pin, for the rest by its number. Then the parts list against the schematic, the paste openings that no part
uses, and the tooling holes. At the end it plants faults and must find every one of them; if not, the check itself is broken.

order.json (the rest: tools.pcb.jlcpcb)
  pin_names     {part: {JLCPCB's pin name: net}} from the data sheet, for a part whose symbol in the schematic has no pin names
  pin_aliases   {JLCPCB's name: the schematic's} for a wrong or different name, e.g. {"OUA": "OUTA"}; for one part: {"U13": {"EP": "GND"}}
  same_as       {part number in the project's parts list: ordered one} for the same part under another name (reel instead of tube) or an approved
                replacement; not needed for resistors and capacitors, whose value, size, tolerance, voltage, dielectric, drift and power (if the list names it) are compared
It cannot see whether JLCPCB's drawing is right, what its page shows, or the mark on the real chip."""
import csv
import io
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

from tools.kicad_cli import KiCad
from .jlcpcb import LOG, MASK, TOOLING, Order

NEAR = 0.65             # mm
SCALE = {"": 1, "R": 1, "Ω": 1, "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "u": 1e-6, "µ": 1e-6, "n": 1e-9, "p": 1e-12}


def sexp(text):
    stack = [[]]
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)', text):
        if m[2] == "(":
            stack.append([])
        elif m[2] == ")":
            x = stack.pop()
            stack[-1].append(x)
        else:
            stack[-1].append(m[1] if m[1] is not None else m[3])
    return stack[0][0]


def kids(x, name):
    return [c for c in x if isinstance(c, list) and c and c[0] == name]


def number(text):
    """4R7, 2n2, 10k, 0.1uF, 100nF, 49.9Ω -> ohm or farad; None if there is no value."""
    s = text.split(",")[0].split()[0] if text.split() else ""
    m = re.match(r"(\d+)([RkKMunpmµ])(\d+)(?!\d*[a-zA-Z])", s)
    if m:
        return float(f"{m[1]}.{m[3]}") * SCALE[m[2]]
    m = re.match(r"([\d.]+)([RkKMunpmµΩ]?)", s)
    return float(m[1]) * SCALE[m[2]] if m and m[1] != "." else None


def described(text, what):
    """The value in JLCPCB's description of a resistor or capacitor."""
    unit = "F" if what == "C" else "Ω"
    m = re.search(rf"(?<![\d.])([\d.]+)\s*([mkMunpµ]?){unit}(?![A-Za-z/])", text)
    return float(m[1]) * SCALE[m[2]] if m else None


def pads_of(board):
    """From the board file as text: (part, pin, x, y up from the file origin, net, half width, half height, angle)."""
    b, out = sexp(board.read_text(encoding="utf-8")), []
    ox, oy = map(float, kids(kids(b, "setup")[0], "aux_axis_origin")[0][1:3])
    for f in kids(b, "footprint"):
        ref = next(c[2] for c in kids(f, "property") if c[1] == "Reference")
        x0, y0, turn = [*map(float, kids(f, "at")[0][1:]), 0][:3]
        a = math.radians(turn)
        for p in kids(f, "pad"):
            x, y = map(float, kids(p, "at")[0][1:3])
            half, own = [float(v) / 2 for v in kids(p, "size")[0][1:3]], [*map(float, kids(p, "at")[0][1:]), 0][2]
            out.append((ref, p[1], x0 + x * math.cos(a) + y * math.sin(a) - ox, oy - (y0 - x * math.sin(a) + y * math.cos(a)), kids(p, "net")[0][-1] if kids(p, "net") else "", *half, own))
    return out


def inside(q, pad):
    """Is the point on the pad? For a big pad whose solder paste is divided into several openings."""
    a, dx, dy = math.radians(-pad[7]), q[0] - pad[2], q[1] - pad[3]
    return abs(dx * math.cos(a) - dy * math.sin(a)) < pad[5] and abs(dx * math.sin(a) + dy * math.cos(a)) < pad[6]


def schematic(path):
    """({part: (value, stays empty)}, {(part, pin): (net, pin's name)})"""
    with tempfile.TemporaryDirectory() as t:
        subprocess.run([str(KiCad(log=LOG).executable), "sch", "export", "netlist", "--format", "kicadsexpr", "-o", f"{t}/n", str(path)], check=True, capture_output=True)
        n = sexp(Path(f"{t}/n").read_text(encoding="utf-8"))
    parts = {kids(c, "ref")[0][1]: (kids(c, "value")[0][1], any(kids(q, "name")[0][1] == "dnp" for q in kids(c, "property"))) for c in kids(kids(n, "components")[0], "comp")}
    pins = {(kids(q, "ref")[0][1], kids(q, "pin")[0][1]): (kids(e, "name")[0][1], re.sub(r"_\d+$", "", (kids(q, "pinfunction") or [["", ""]])[0][1])) for e in kids(kids(n, "nets")[0], "net") for q in kids(e, "node")}
    return parts, pins


def openings(gerber):
    """[(x, y, diameter or None)] in mm of everything drawn in a paste or mask file: flashes, and areas by the middle of their box."""
    if "%MOMM*%" not in gerber or not (m := re.search(r"%FSLAX\d(\d)Y\d\1\*%", gerber)):
        raise ValueError("Unexpected number format in the Gerber file")
    k = 10 ** -int(m[1])
    round_ = {m[1]: float(m[2]) for m in re.finditer(r"%ADD(\d+)C,([\d.]+)\*%", gerber)}
    out, x, y, tool, area = [], 0, 0, None, None
    for line in re.sub(r"%[^%]*%", "", gerber).split("*"):
        line = line.strip()
        if line == "G36":
            area = []
        elif line == "G37":
            a = [[f(q[i] for q in area) for f in (min, max)] for i in (0, 1)]
            out.append((sum(a[0]) / 2, sum(a[1]) / 2, None))
            area = None
        elif m := re.fullmatch(r"(?:G54)?D(\d+)", line):
            if int(m[1]) > 9:
                tool = m[1]
        elif m := re.fullmatch(r"(?:G0?[123])?(?:X(-?\d+))?(?:Y(-?\d+))?(?:I-?\d+)?(?:J-?\d+)?D0?([123])", line):
            x, y = int(m[1]) * k if m[1] else x, int(m[2]) * k if m[2] else y
            if area is not None:
                area.append((x, y))
            elif m[3] == "3":
                out.append((x, y, round_.get(tool)))
    return out


def grade(text, number_=None, footprint=""):
    """What a resistor or capacitor promises: tolerance and drift (smaller is better), voltage and power (larger is better), dielectric, size. From a note or a description."""
    text = text.replace("NP0", "C0G")
    first = lambda pattern: next((float(m) for m in re.findall(pattern, text)), None)  # noqa: E731
    letter = re.match(r"C\d{4}C\d{3}([FGJKM])", number_ or "")           # KEMET's number names the tolerance
    return dict(percent=first(r"([\d.]+) ?%") or (dict(F=1, G=2, J=5, K=10, M=20)[letter[1]] if letter else None), ppm=first(r"(\d+) ?ppm"), volt=first(r"(?<![\d.])(\d+) ?V(?![A-Za-z])"),
                watt=next((float(m) * SCALE[k] for m, k in re.findall(r"(?<![\d.])([\d.]+) ?(m?)W(?![A-Za-z])", text)), None), kind=next((k for k in ("C0G", "X7R", "X5R") if k in text), None),
                size=next((m for m in re.findall(r"(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)", f"{footprint} {text}")), None))


def worse(listed, note, value, part, footprint=""):
    """In what an ordered resistor or capacitor is worse than the one in the project's parts list."""
    old, new = grade(f"{note} {value}", listed, footprint), grade(part["description"])
    return [f"{k} {new[k]} instead of {v}" for k, v in old.items() if v is not None and (new[k] is None or (new[k] != v if k in ("kind", "size") else new[k] < v if k in ("volt", "watt") else new[k] > v))]


def clean(name, aliases):
    name = re.sub(r"[^A-Z0-9+\-]", "", name.upper())
    return re.sub(r"[^A-Z0-9+\-]", "", aliases.get(name, name).upper())


def check(order, bom, cpl, paste, pads, parts, pins):
    bad = []
    say = bad.append
    fitted = {r for r, (_, empty) in parts.items() if not empty and r not in order.by_hand and order.is_part(r)}
    lines = [(r, row) for row in bom for r in row["Designator"].split(",") if r]
    for what, x in (("parts list", [r for r, _ in lines]), ("placement", [c["Designator"] for c in cpl])):
        if len(x) != len(set(x)):
            say(f"{what}: a part twice")
        if set(x) != fitted:
            say(f"{what}: {sorted(set(x) ^ fitted)} missing or too many")
    code, used, met = {r: key(row) for r, row in lines}, set(), set()
    big = [p for p in pads if max(p[5:7]) > 1]
    for r, c in code.items():
        part, value = order.library.get(c), parts.get(r, ("", 0))[0]
        if not part:
            say(f"{r}: {c} unknown")
            continue
        if order.bom:
            line = order.listed.get(r, {"MPN": "", "Note": ""})
            same = part["part"] in (line["MPN"], order.same_as.get(line["MPN"])) or plain(part["part"]) == plain(line["MPN"])
            if not same and not re.match(r"[RC]\d", r):
                say(f"{r}: parts list {line['MPN']}, ordered {part['part']}")
            if same and (not re.match(r"[RC]\d", r) or described(part["description"], r[0]) is None):
                continue
            if faults := [] if same else worse(line["MPN"], line["Note"], value, part, line.get("Footprint", "").split(":")[-1]):
                say(f"{r}: {part['part']} is worse than {line['MPN']}: {', '.join(faults)}")
        if re.match(r"[RC]\d", r):
            text = part["description"]
            want, real = number(value), described(text, r[0])
            if not want or not real or abs(real / want - 1) > .002:
                say(f"{r}: schematic {value}, ordered {text[:60]}")
            for word, there in (("C0G", "C0G"), ("NP0", "C0G"), ("0.1%", "±0.1%"), ("0.5%", "±0.5%")):
                if word in value and there not in text:
                    say(f"{r}: schematic {value}, ordered {text[:60]}")
        elif not order.bom and value.split(",")[0].split()[0].upper() not in part["part"].upper():
            say(f"{r}: schematic {value}, ordered {part['part']}")
    for c in cpl:
        r = c["Designator"]
        part = order.library.get(code.get(r))
        if not part:
            continue
        if c["Layer"] != "Top":
            say(f"{r}: side {c['Layer']}")
        a = math.radians(float(c["Rotation"]))
        X, Y = (float(c[k].removesuffix("mm")) for k in ("Mid X", "Mid Y"))
        for num, x, y in part["pads_y_up_mm"]:
            at = X + x * math.cos(a) - y * math.sin(a), Y + x * math.sin(a) + y * math.cos(a)
            i = min(range(len(paste)), key=lambda i: math.dist(paste[i][:2], at))
            field = [p for p in big if p[0] == r and math.dist(p[2:4], at) < NEAR]
            windows = {k for k, q in enumerate(paste) for p in field if inside(q, p)}
            used |= windows or {i}
            if not windows and math.dist(paste[i][:2], at) > NEAR:
                say(f"{r} pin {num}: nearest paste opening {math.dist(paste[i][:2], at):.2f} mm away")
                continue
            p = min(pads, key=lambda p: math.dist(p[2:4], at))
            if p[0] != r:
                say(f"{r} pin {num}: lies on {p[0]}")
                continue
            met.add(p[:2])
            if re.match(r"[RCL]\d", r) and len(part["pads_y_up_mm"]) == 2:
                continue                                            # no direction
            net, name = pins.get((r, num), ("", ""))[0], part["pin_names"].get(num, num)
            if {n.replace("C", "K") for n in part["pin_names"].values()} == {"A", "K"}:       # a diode: by its end, not by the number
                net = next((n for (s, _), (n, f) in pins.items() if s == r and f == name.replace("C", "K")), net)
            if name != num and len(part["pads_y_up_mm"]) > 2:
                if r in order.pin_names:
                    nets = {order.pin_names[r].get(name)}
                else:
                    own = order.pin_aliases.get(r, order.pin_aliases)
                    nets = {n for (s, _), (n, f) in pins.items() if s == r and clean(f, own) == clean(name, own)}
                    if len(nets) > 1 and clean(pins.get((r, num), ("", ""))[1], own) == clean(name, own):
                        nets = {net}                                # a name that several pins share, for example two that stay open
                if len(nets) != 1:
                    say(f"{r} pin {num} {name}: no such name in the schematic, or on several nets: {sorted({f for (s, _), (_, f) in pins.items() if s == r})}")
                    continue
                net = nets.pop() or ""
            if p[4].split("/")[-1] != net.split("/")[-1]:
                say(f"{r} pin {num} {name}: board {p[4]}, schematic {net}")
    left = {p[0] for i in range(len(paste)) if i not in used for p in [min(pads, key=lambda p: math.dist(p[2:4], paste[i][:2]))] if p[:2] not in met}      # one pad of several pieces is one pad
    if left:
        say(f"paste openings without a placed part: {sorted(left)}")
    return bad


def key(row):
    """Of a line of the parts list: JLCPCB's number, or the maker's for a part that has none there."""
    return row["JLCPCB Part #"] or row["Comment"].split()[-1]


def plain(number_):
    return re.sub(r"#(TR)?PBF$", "", number_)


def tooling(z, rails=False):
    """The tooling holes in the zip: two or three without plating, with the wider solder mask on both sides; none if JLCPCB puts them into its rails."""
    text = z.read(next(n for n in z.namelist() if n.endswith("NPTH.drl"))).decode()
    size, at, now, bad = {m[1]: float(m[2]) for m in re.finditer(r"^T(\d+)C([\d.]+)", text, re.M)}, [], None, []
    if "METRIC" not in text:
        raise ValueError("Drill file not in mm")
    for line in text.split("%", 1)[1].splitlines():
        if m := re.fullmatch(r"T(\d+)", line):
            now = size.get(m[1])
        elif (m := re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", line)) and now == TOOLING:
            at.append((float(m[1]), float(m[2])))
    if rails:
        return [f"{len(at)} tooling holes in the board, but JLCPCB puts them into the rails"] if at else [], at
    if len(at) not in (2, 3):
        bad.append(f"{len(at)} tooling holes of {TOOLING} mm")
    for end in (".gts", ".gbs"):
        mask = openings(z.read(next(n for n in z.namelist() if n.endswith(end))).decode())
        for p in at:
            wide = [d for x, y, d in mask if math.dist((x, y), p) < .01]
            if len(wide) != 1 or not wide[0] or abs(wide[0] - TOOLING - 2 * MASK) > .002:
                bad.append(f"solder mask {end} at the tooling hole {p}: {wide}")
    return bad, at


def planted(order, bom, cpl, paste, pads, parts):
    """{fault: (bom, cpl, paste)}, made from the order itself."""
    code = {r: key(row) for row in bom for r in row["Designator"].split(",")}
    turned = lambda ref, by: [{**c, "Rotation": str((float(c["Rotation"]) + by) % 360)} if c["Designator"] == ref else c for c in cpl]  # noqa: E731
    cut = lambda ref: [{**x, "Designator": ",".join(d for d in x["Designator"].split(",") if d != ref)} for x in bom]  # noqa: E731
    out = {}
    for c in cpl:
        r = c["Designator"]
        direction = not (re.match(r"[RCL]\d", r) and len(order.library[code[r]]["pads_y_up_mm"]) == 2)
        if direction:
            out[f"{r} turned by 180"] = (bom, turned(r, 180), paste)
            out[f"{r} turned by 90"] = (bom, turned(r, 90), paste)
    first = cpl[0]["Designator"]
    out[f"{first} not in the parts list"] = (cut(first), cpl, paste)
    out[f"{first} not placed"] = (bom, cpl[1:], paste)
    out[f"{first} placed twice"] = (bom, cpl + cpl[:1], paste)
    out["file origin 1 mm off"] = (bom, [{**c, "Mid X": f"{float(c['Mid X'][:-2]) + 1}mm"} for c in cpl], paste)
    out["all on the bottom"] = (bom, [{**c, "Layer": "Bottom"} for c in cpl], paste)
    for kind in "RC":
        rows = [i for i, x in enumerate(bom) if re.match(kind + r"\d", x["Designator"])]
        for i, j in zip(rows, rows[1:]):
            new = [dict(x) for x in bom]
            for column in ("Comment", "JLCPCB Part #"):
                new[i][column], new[j][column] = bom[j][column], bom[i][column]
            out[f"numbers of {bom[i]['Designator']} and {bom[j]['Designator']} exchanged"] = (new, cpl, paste)
    for r in [r for r in [*order.by_hand, *(r for r, (_, empty) in parts.items() if empty)] if any(p[0] == r for p in pads)]:
        out[f"{r} placed"] = (bom, cpl + [{**cpl[0], "Designator": r}], paste)
        out[f"paste left on {r}"] = (bom, cpl, paste + [(p[2], p[3], None) for p in pads if p[0] == r])
    return out


def run(order, folder):
    folder = Path(folder)
    z = zipfile.ZipFile(next(folder.glob("*-gerbers.zip")))
    if z.testzip():
        raise ValueError("The zip is damaged")
    paste = openings(z.read(next(n for n in z.namelist() if n.endswith(".gtp"))).decode())
    read = lambda end: list(csv.DictReader(io.StringIO(next(folder.glob(end)).read_text(encoding="utf-8"))))  # noqa: E731
    bom, cpl, pads, (parts, pins) = read("*-bom.csv"), read("*-cpl.csv"), pads_of(order.board), schematic(order.schematic)
    base = check(order, bom, cpl, paste, pads, parts, pins)
    more, holes = tooling(z, order.assembly == "standard")
    faults = {k: [x for x in check(order, *f[:2], f[2], pads, parts, pins) if x not in base] for k, f in planted(order, bom, cpl, paste, pads, parts).items()}
    missed = [k for k, v in faults.items() if not v]
    return dict(problems=base + more, placed=len(cpl), pins_checked=sum(len(order.library[key(row)]["pads_y_up_mm"]) * len(row["Designator"].split(",")) for row in bom), paste_openings=len(paste), tooling_holes=holes,
                planted_faults=len(faults), planted_faults_missed=missed, examples={k: v[0] for k, v in list(faults.items())[:6] if v}, passed=not base and not more and not missed)


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    r = run(Order(sys.argv[1]), sys.argv[2])
    out = Path(sys.argv[2]) / "validation/independent-check.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(r, indent=1, ensure_ascii=False))
    raise SystemExit(not r["passed"])


if __name__ == "__main__":
    main()
