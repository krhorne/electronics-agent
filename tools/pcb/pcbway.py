"""Make a PCBWay order package from a routed and checked board: Gerbers, drill files, parts list, placement file.

    python -m tools.pcb.pcbway holes <board.kicad_pcb>
    python -m tools.pcb.pcbway board <routed_folder> <new_board_folder>
    python -m tools.pcb.pcbway files <board_folder> <bom.csv> <new_order_folder> <name> <texts.json>

`board` copies the routed board and changes only what PCBWay's own limits ask for (its pages, read 2026-12-22):
  part names and legends   0.15 mm line (minimum character width 0.15 mm, height 0.8 mm; capabilities.html)
  solder mask openings     0.05 mm around each pad (2 mil: advanced-pcb-capabilities.html)
  stackup data             PCBWay's standard 4 layers, 1.6 mm, 1 oz inside (multi-layer-laminated-structure.html, number 1)
  file origin              the lower left corner of the board, so that all coordinates are positive
Copper, holes, outline and part positions stay as they are; tools.pcb.gerber_check proves it on the finished files.
`holes` lists the holes that stand closer together than PCBWay allows (0.28 mm, edge to edge). KiCad's own rule may be lower and pass them, so
`board` and `files` run it too, and refuse such a board.
`files` writes what PCBWay asks for: RS-274X Gerbers and Excellon drill files with KiCad's names, a parts list with the columns of its
sample file, and a placement file (surface-mount parts, mm) with the columns of its sample file, and an assembly drawing.
It sends nothing. Needs openpyxl and PyMuPDF. Human approval is required before the files go to PCBWay.
"""
import csv
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import command

LOG = "logs/pcb-layout.jsonl"
LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "F.Mask", "B.Mask", "F.Paste", "F.Silkscreen", "Edge.Cuts"]
STACK = {"In1.Cu": 0.035, "In2.Cu": 0.035, "dielectric 1": 0.1855, "dielectric 2": 1.03, "dielectric 3": 0.1855}
EPS = {"dielectric 1": 4.74, "dielectric 2": 4.6, "dielectric 3": 4.74}
BOM_HEAD = ["Item #", "Designator", "Qty", "Manufacturer", "Mfg Part #", "Description / Value", "Package/Footprint", "Type", "Your Instructions / Notes"]
POS_HEAD = ["Designator", "Footprint", "Mid X", "Mid Y", "Ref X", "Ref Y", "Pad X", "Pad Y", "TB", "Rotation", "Comment"]
HOLE_GAP = 0.28   # mm, hole edge to hole edge: capabilities.html, read 2026-12-22
TOLERANCE = {"F": "1 %", "J": "5 %", "K": "10 %"}   # sixth letter group of a KEMET C....Cnnn_ number

# Run by KiCad's own Python: positions of all parts, y upwards from the lower left corner of the board.
DUMP = r"""
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); o = b.GetDesignSettings().GetAuxOrigin(); out = []
at = lambda p: [round((p.x - o.x) / 1e6, 4), round((o.y - p.y) / 1e6, 4)]
def poly(p):
    s = pcbnew.SHAPE_POLY_SET(); p.TransformShapeToPolygon(s, pcbnew.F_Cu, 0, 5000, pcbnew.ERROR_INSIDE); return s
def lines(g):
    kind, c = g.GetShape(), []
    if kind == pcbnew.SHAPE_T_SEGMENT: c = [g.GetStart(), g.GetEnd()]
    if kind == pcbnew.SHAPE_T_RECT: c = list(g.GetRectCorners())
    if kind == pcbnew.SHAPE_T_POLY: o1 = g.GetPolyShape().Outline(0); c = [o1.CPoint(k) for k in range(o1.PointCount())]
    if len(c) > 2: c = c + c[:1]
    return [[at(p), at(q)] for p, q in zip(c, c[1:])]
for f in b.GetFootprints():
    if f.IsExcludedFromPosFiles() and f.IsExcludedFromBOM(): continue
    pads = [p for p in f.Pads() if p.GetNumber()]; q = [p.GetBoundingBox() for p in pads]
    mid = pcbnew.VECTOR2I((min(r.GetLeft() for r in q) + max(r.GetRight() for r in q)) // 2, (min(r.GetTop() for r in q) + max(r.GetBottom() for r in q)) // 2)
    out.append(dict(ref=f.GetReference(), value=f.GetValue(), footprint=f.GetFPIDAsString().split(":")[-1], mid=at(mid), anchor=at(f.GetPosition()),
                    pad1=at(next(p for n in ("1", "A1") for p in pads if p.GetNumber() == n).GetPosition()), rotation=f.GetOrientationDegrees() % 360, bottom=f.IsFlipped(),
                    pads=[[at(p.GetPosition()), [[(q.CPoint(k).x - o.x) / 1e6, (o.y - q.CPoint(k).y) / 1e6] for k in range(q.PointCount())]] for p in pads
                          for s in [poly(p)] for q in [s.Outline(0)]],
                    body=[s for g in f.GraphicalItems() if g.GetLayer() == pcbnew.F_Fab and g.GetClass() == "PCB_SHAPE" for s in lines(g)],
                    smd=bool(f.GetAttributes() & pcbnew.FP_SMD), dnp=f.IsDNP()))
json.dump(out, open(sys.argv[2], "w"))
"""


def natural(ref):
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return m[1], int(m[2])


def for_pcbway(text, corner):
    """The board file's text with PCBWay's limits; everything else is untouched."""
    def swap(pattern, new, count):
        nonlocal text
        text, n = re.subn(pattern, new, text, flags=re.S)
        if n != count:
            raise ValueError(f"{pattern!r}: {n} places, expected {count}")
    if re.search(r"\(aux_axis_origin", text):
        raise ValueError("The board already has a file origin")
    swap(r"\(size 0\.8 0\.8\)(\s*)\(thickness 0\.12\)", r"(size 0.8 0.8)\1(thickness 0.15)", len(re.findall(r"\(thickness 0\.12\)", text)))
    swap(r"\(pad_to_mask_clearance 0\)", "(pad_to_mask_clearance 0.05)", 1)
    for layer, t in STACK.items():
        swap(rf'(\(layer "{re.escape(layer)}"\s*\(type "[^"]*"\)\s*\(thickness )[\d.]+\)', rf"\g<1>{t})", 1)
    for layer, e in EPS.items():
        swap(rf'(\(layer "{layer}".*?\(epsilon_r )[\d.]+\)', rf"\g<1>{e})", 1)
    swap(r"\(pcbplotparams", f"(aux_axis_origin {corner[0]:g} {corner[1]:g})\n\t\t(pcbplotparams", 1)
    return text


def drill_holes(text):
    """Holes of one KiCad Excellon file in mm: [(x1, y1, x2, y2, diameter)]; a round hole has the same two ends, a slot its two centres."""
    if "\nMETRIC" not in text or "decimal}" not in text:
        raise ValueError("Expected KiCad's drill file in mm with decimal points")
    sizes, size, out = {}, None, []
    for line in text.split("\n%\n", 1)[0].splitlines():
        if m := re.fullmatch(r"T(\d+)C([\d.]+)", line):
            sizes[m[1]] = float(m[2])
    for line in text.split("\n%\n", 1)[1].splitlines():
        if m := re.fullmatch(r"T(\d+)", line):
            size = sizes.get(m[1])
        elif line.startswith("X"):
            m = re.fullmatch(r"X([-\d.]+)Y([-\d.]+)(?:G85X([-\d.]+)Y([-\d.]+))?", line)
            if not m or size is None:
                raise ValueError(f"Drill line not understood: {line}")
            a = float(m[1]), float(m[2])
            out.append((*a, *((float(m[3]), float(m[4])) if m[3] else a), size))
        elif line not in ("G90", "G05", "M30", "T0", "") and not line.startswith(";"):
            raise ValueError(f"Drill line not understood: {line}")
    return out


def between(p, q):
    """Distance between the centre lines of two holes or slots."""
    def point(x, y, s):
        dx, dy = s[2] - s[0], s[3] - s[1]
        k = max(0, min(1, ((x - s[0]) * dx + (y - s[1]) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
        return math.hypot(x - s[0] - k * dx, y - s[1] - k * dy)
    side = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])  # noqa: E731
    a, b, c, d = p[:2], p[2:4], q[:2], q[2:4]
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(point(*a, q), point(*b, q), point(*c, p), point(*d, p))


def hole_gaps(holes, limit=HOLE_GAP):
    """(smallest gap, [(gap, hole, hole)] below the limit), edge to edge."""
    close, least, big = [], math.inf, max((h[4] for h in holes), default=0)
    order = sorted((min(h[0], h[2]), max(h[0], h[2]), h) for h in holes)
    for i, (_, right, p) in enumerate(order):
        for left, _, q in order[i + 1:]:
            if left - right > max(limit, 1) + big:
                break
            gap = between(p, q) - (p[4] + q[4]) / 2
            least = min(least, gap)
            if gap < limit - 1e-6:
                close.append((round(gap, 3), p, q))
    return least, sorted(close)


def holes(pcb):
    """All holes of a board, from the drill files KiCad makes of it (the board's own coordinates, y downwards)."""
    tool = KiCad(log=LOG)
    with tempfile.TemporaryDirectory() as tmp:
        r = command([tool.executable, "pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th", "--drill-origin", "absolute", "--output", f"{tmp}/", pcb], LOG, timeout=300)
        if r.returncode:
            raise RuntimeError(r.stderr[-1500:])
        found = [h for f in sorted(Path(tmp).glob("*.drl")) for h in drill_holes(f.read_text(encoding="utf-8"))]
    if not found:
        raise ValueError("No holes found")
    return [(x1, -y1, x2, -y2, d) for x1, y1, x2, y2, d in found]


def check_holes(pcb):
    """Refuse a board with holes closer together than PCBWay allows."""
    least, close = hole_gaps(holes(pcb))
    if close:
        raise ValueError(f"{len(close)} pairs of holes stand closer than PCBWay's {HOLE_GAP} mm: " + "; ".join(
            f"{gap:.3f} mm at ({p[0]:g}, {p[1]:g}) and ({q[0]:g}, {q[1]:g})" for gap, p, q in close))
    return least


def edge_points(text):
    return [tuple(map(float, q)) for part in re.findall(r"\n\t\(gr_(?:line|rect|arc)\n(.*?)\n\t\)", text, re.S) if '"Edge.Cuts"' in part
            for q in re.findall(r"\((?:start|mid|end) ([-\d.]+) ([-\d.]+)\)", part)]


def board(source, target):
    source, target = Path(source), Path(target)
    if target.exists():
        raise ValueError("New folder required")
    spec = json.loads((source / "layout-spec.json").read_text(encoding="utf-8"))
    check_holes(source / "native" / f"{spec['name']}.kicad_pcb")
    (target / "validation").mkdir(parents=True)
    for part in ("native", "source"):
        shutil.copytree(source / part, target / part)
    shutil.copy2(source / "layout-spec.json", target)
    shutil.copy2(source / "validation/netlist.xml", target / "validation")
    file = target / "native" / f"{spec['name']}.kicad_pcb"
    text = file.read_text(encoding="utf-8")
    xy = edge_points(text)
    file.write_text(for_pcbway(text, (min(q[0] for q in xy), max(q[1] for q in xy))), encoding="utf-8")
    return file


def package(footprint):
    """Short package name, as an assembler writes it."""
    m = re.match(r"[CR]_(\d{4})_", footprint)
    if m:
        return m[1]
    return re.sub(r"^(D_|Fuse_|Relay_DPDT_)", "", footprint).split("_P0.")[0].split("_P1.")[0]


def describe(row, info):
    """Description for the parts list from the checked record; info gives the words for parts that are not R or C."""
    mpn, note, value = row["MPN"], row["Note"], row["Value"].split()[0]
    kind = natural(row["References"].split()[0])[0]
    if mpn in info:
        return info[mpn]
    if kind == "C":
        size, dielectric, volts = re.match(r"(\d{4}) (\w+) (\d+ V)", note).groups()
        return f"Ceramic capacitor {value[:-1]} {value[-1]}F, {volts}, {dielectric}, {TOLERANCE[re.match(r'C[0-9]{4}C[0-9]{3}(.)', mpn)[1]]}, {size}"
    if kind == "R":
        value = re.sub(r"R$", "", value)
        value = f"{value[:-1]} k" if value.endswith("k") else f"{value[:-1]} M" if value.endswith("M") else f"{value} "
        film = "Thin film resistor" if mpn.startswith("TNPW") else "Thick film resistor"
        return f"{film} {value}ohm, " + ", ".join(note.split(", ")[:2])
    raise ValueError(f"No description for {mpn}")


def bom_rows(rows, parts, extra):
    """One line per manufacturer part number. extra: {"describe": {mpn: text}, "headers": {footprint: [maker, mpn, text]}, "notes": {mpn: text}}.
    Parts that the board marks "do not populate" are left out: what is on the list gets bought and fitted."""
    lines = {}
    empty = {r for r, p in parts.items() if p["dnp"]}
    listed = [r for row in rows for r in row["References"].split()]
    if sorted(listed) != sorted(parts):
        raise ValueError(f"Parts list and board differ: {sorted(set(listed) ^ set(parts))}")
    for row in rows:
        fitted = [r for r in row["References"].split() if r not in empty]
        if not fitted:
            continue
        maker, mpn, text = row["Manufacturer"], row["MPN"], None
        footprint = row["Footprint"].split(":")[-1]
        if footprint in extra["headers"]:
            maker, mpn, text = extra["headers"][footprint]
        text = text or describe(row, extra["describe"])
        line = lines.setdefault(mpn, {"refs": [], "maker": maker, "text": text, "package": package(footprint)})
        if (line["maker"], line["text"], line["package"]) != (maker, text, package(footprint)):
            raise ValueError(f"{mpn}: two different records")
        line["refs"] += fitted
    out = []
    for mpn, line in lines.items():
        refs = sorted(line["refs"], key=natural)
        smd = {parts[r]["smd"] for r in refs}
        if len(smd) != 1:
            raise ValueError(f"{mpn}: surface-mount and through-hole mixed")
        out.append([None, ",".join(refs), len(refs), line["maker"], mpn, line["text"], line["package"], "SMD" if smd.pop() else "thru-hole", extra["notes"].get(mpn, "")])
    out.sort(key=lambda r: natural(r[1].split(",")[0]))
    for i, r in enumerate(out, 1):
        r[0] = i
    refs = [r for line in out for r in line[1].split(",")]
    assert sorted(refs) == sorted(set(parts) - empty)
    return out


def pos_rows(parts, mpn):
    mm = lambda v: f"{v:.3f}mm"  # noqa: E731
    return [[p["ref"], package(p["footprint"]), *(mm(v) for k in ("mid", "anchor", "pad1") for v in p[k]), "B" if p["bottom"] else "T", f"{p['rotation']:.2f}", mpn[p["ref"]]]
            for p in sorted(parts, key=lambda p: natural(p["ref"])) if p["smd"] and not p["dnp"]]


def sheet(path, title, head, rows, widths):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    book = Workbook()
    page = book.active
    page.title = title
    page.append(head)
    for r in rows:
        page.append(r)
    for i, w in enumerate(widths, 1):
        page.column_dimensions[get_column_letter(i)].width = w
    for row in page.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            cell.font = Font(bold=cell.row == 1)
    page.freeze_panes = "A2"
    book.save(path)


def fitting(parts):
    empty = sorted((p["ref"] for p in parts if p["dnp"]), key=natural)
    if not empty:
        return f"All {len(parts)} are fitted."
    return f"{len(parts) - len(empty)} are fitted. DO NOT FIT {' and '.join(empty)}: leave their holes open."


def assembly_drawing(path, title, parts, size, banded):
    """One A4 page: pads, bodies, every part name, a red dot at pin 1, and K at the cathode of the diodes in `banded`. Two-pad parts without
    a direction get no dot. Parts that stay empty are drawn red and dashed, with the words EMPTY."""
    import fitz
    page = (book := fitz.open()).new_page(width=842, height=595)
    k = min(790 / size[0], 500 / size[1])
    x0, y0 = (842 - k * size[0]) / 2, 62 + k * size[1]
    xy = lambda p: fitz.Point(x0 + k * p[0], y0 - k * p[1])  # noqa: E731
    page.insert_text((x0, 28), title, fontsize=13, fontname="hebo")
    page.insert_text((x0, 44), f"Top side, seen from above, {size[0]:g} x {size[1]:g} mm. Red dot: pin 1. K: cathode (band). All parts are on the top side. " + fitting(parts), fontsize=9)
    page.draw_rect(fitz.Rect(xy((0, size[1])), xy((size[0], 0))), color=(0, 0, 0), width=1)
    for p in parts:
        for _, ring in p["pads"]:
            page.draw_polyline([xy(q) for q in ring + ring[:1]], color=None, fill=(.80, .84, .88))
        for a, b in p["body"]:
            page.draw_line(xy(a), xy(b), **(dict(color=(.8, 0, 0), width=.8, dashes="[3 3]") if p["dnp"] else dict(color=(.25, .25, .25), width=.5)))
    for p in parts:
        ends = [q for line in p["body"] for q in line]
        w, h = (max(q[i] for q in ends) - min(q[i] for q in ends) for i in (0, 1))
        c = [(max(q[i] for q in ends) + min(q[i] for q in ends)) / 2 for i in (0, 1)]
        upright = h > 1.3 * w
        length = fitz.get_text_length(p["ref"], "hebo", 1)
        f = min(11, .92 * k * max(w, h) / length, .95 * k * min(w, h))
        m = xy(c)
        spot = (m.x + .35 * f, m.y + length * f / 2) if upright else (m.x - length * f / 2, m.y + .35 * f)
        if p["ref"].startswith("D"):   # the diode symbol on the body would run through the name
            a, b = (.45 * f, length * f / 2 + 1) if upright else (length * f / 2 + 1, .45 * f)
            page.draw_rect(fitz.Rect(m.x - a, m.y - b, m.x + a, m.y + b), color=None, fill=(1, 1, 1))
        if p["dnp"]:
            label = f"{p['ref']} EMPTY"
            page.insert_text((m.x - fitz.get_text_length(label, "hebo", 9) / 2, m.y + 3), label, fontsize=9, fontname="hebo", color=(.8, 0, 0))
            continue
        page.insert_text(spot, p["ref"], fontsize=f, fontname="hebo", rotate=90 if upright else 0)
        if p["ref"] in banded:
            q = xy(p["pad1"])
            page.insert_text((q.x - 2, q.y + 2), "K", fontsize=6.5, fontname="hebo", color=(.8, 0, 0))
        elif len(p["pads"]) > 2 or not p["smd"]:
            page.draw_circle(xy(p["pad1"]), 1.7, color=None, fill=(.85, 0, 0))
    book.save(path)


def files(folder, bom_csv, out, name, extra):
    folder, out = Path(folder), Path(out)
    if out.exists():
        raise ValueError("New folder required")
    spec = json.loads((folder / "layout-spec.json").read_text(encoding="utf-8"))
    pcb = folder / "native" / f"{spec['name']}.kicad_pcb"
    least = check_holes(pcb)
    out.mkdir(parents=True)
    tool = KiCad(log=LOG)
    gerber = out / "gerber"
    gerber.mkdir()
    # The saved zone fills are plotted (no --check-zones): they are the ones that were checked and reviewed.
    for argv in (["gerbers", "--layers", ",".join(LAYERS), "--no-protel-ext", "--subtract-soldermask", "--no-netlist", "--use-drill-file-origin", "--output", f"{gerber}/", pcb],
                 ["drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th", "--drill-origin", "plot", "--output", f"{gerber}/", pcb]):
        r = command([tool.executable, "pcb", "export", *argv], LOG, timeout=300)
        if r.returncode:
            raise RuntimeError(r.stderr[-1500:])
    for job in gerber.glob("*.gbrjob"):
        job.unlink()
    with tempfile.TemporaryDirectory() as tmp:
        script, table = Path(tmp) / "dump.py", Path(tmp) / "parts.json"
        script.write_text(DUMP, encoding="utf-8")
        subprocess.run([str(host.python(tool.executable)), str(script), str(pcb), str(table)], check=True, capture_output=True)
        parts = {p["ref"]: p for p in json.loads(table.read_text(encoding="utf-8"))}
    with open(bom_csv, encoding="utf-8-sig", newline="") as stream:
        bom = bom_rows(list(csv.DictReader(stream)), parts, extra)
    outline = [round((max(q) - min(q)), 3) for q in zip(*edge_points(pcb.read_text(encoding="utf-8")))]
    assembly_drawing(out / f"{name}-assembly.pdf", f"{name}: assembly drawing", list(parts.values()), outline, extra["banded"])
    pos = pos_rows(parts.values(), {r: line[4] for line in bom for r in line[1].split(",")})
    sheet(out / f"{name}-bom.xlsx", "BOM", BOM_HEAD, bom, (7, 34, 6, 20, 26, 48, 24, 10, 60))
    sheet(out / f"{name}-centroid.xlsx", "Centroid", POS_HEAD, pos, (12, 28, 12, 12, 12, 12, 12, 12, 5, 10, 26))
    with zipfile.ZipFile(out / f"{name}-gerbers.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(gerber.iterdir()):
            z.write(f, f.name)
    return {"smallest_hole_gap_mm": round(least, 3), "unique": len(bom), "smd": len(pos), "through_hole": sum(line[2] for line in bom if line[7] != "SMD"), "not_fitted": sorted((r for r, p in parts.items() if p["dnp"]), key=natural), "gerber_files": sorted(f.name for f in gerber.iterdir())}


if __name__ == "__main__":
    if sys.argv[1] == "holes":
        try:
            print(f"Smallest gap between two holes: {check_holes(sys.argv[2]):.3f} mm (limit {HOLE_GAP} mm)")
        except ValueError as exc:
            raise SystemExit(str(exc))
    elif sys.argv[1] == "board":
        print(board(*sys.argv[2:4]))
    elif sys.argv[1] == "files":
        extra = json.loads(Path(sys.argv[6]).read_text(encoding="utf-8"))
        print(json.dumps(files(*sys.argv[2:6], extra), indent=1))
    else:
        raise SystemExit(__doc__)
