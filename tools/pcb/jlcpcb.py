"""JLCPCB order files for a board with assembly: parts data, assembly rules, Gerbers, parts list (BOM), placement file (CPL), drawing.

    python -m tools.pcb.jlcpcb search "<part number or words>"          parts in JLCPCB's stock, with number, price and stock
    python -m tools.pcb.jlcpcb library <parts.csv> <library.json>       for each row: is it the right part, stock, price, JLCPCB's own drawing
                                                                        (drawings are kept in the folder easyeda beside it)
    python -m tools.pcb.jlcpcb board <order.json>                       the assembly rules KiCad's DRC does not know
    python -m tools.pcb.jlcpcb files <order.json> <new_order_folder>    all files; then run  python -m tools.pcb.jlcpcb_check

It sends nothing to JLCPCB. An order needs the user's approval and a review by another AI (AGENTS.md).

parts.csv   Value,JLCPCB,Manufacturer,Part number,Must say     one row for each value in the schematic; "Must say": words that the description
            must contain, separated by |, e.g. 22uF|25V|X7R
            "Schematic part" in place of "Value", when order.json names the project's parts list: one row for each part number in that list
            "Drawing", optional, for a part that JLCPCB does not stock: the C-number of a part in the same package, whose drawing gives the rotation
            (its own, if it has one). "JLCPCB" may then be empty. JLCPCB has to buy such a part first (Global Sourcing), or it is soldered by hand
order.json  paths count from the file itself:
  name, title       of the files; heading of the drawing
  board, schematic  .kicad_pcb and .kicad_sch
  checked           optional: report.json of the checked board; its hash must be that of the board
  parts, library    the two files above
  by_hand           {part: what to buy}: on the board, not fitted by JLCPCB
  not_parts         beginnings of names that are no parts, default ["TP", "TH", "FID", "MH", "H"]
  bom               optional: the project's own parts list with the columns References and MPN, when several parts share a value
  boards            how many boards get parts, default 2; the report names the parts with less stock than that
  assembly          "economic" (default): tooling holes in the board, parts 2.5 mm from its edge. "standard": JLCPCB adds rails with holes and marks,
                    so parts may stand closer to the edge; needed for nearly every board with rare parts, because it costs less for each kind
  banded            diodes whose end with the band gets a K in the drawing
  their_pins        {part: {JLCPCB's pad number: ours}} where its drawing counts the pads differently, e.g. {"U19": {"6": "3"}} for the tab of a TO-252
  pin_names, pin_aliases, same_as     only for jlcpcb_check, see there

Rotation: JLCPCB counts it from the way its own library draws the part, which is often not KiCad's way. It is not copied but found: the quarter turn
that lays JLCPCB's pads, pin by pin, on ours. Solder paste: only where JLCPCB fits a part, so that the other pads arrive flat for soldering by hand.
Only parts on the top side. Data come from two public services that are not JLCPCB's: easyeda.com (its library) and
jlcsearch.tscircuit.com (an index of its stock). JLCPCB's own page decides.
"""
import argparse
import csv
from datetime import date
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.parse
import zipfile

from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import command, fingerprint
from .pcbway import DUMP, hole_gaps, holes, natural, package

LOG = "logs/jlcpcb.jsonl"
NOT_PARTS = ("TP", "TH", "FID", "MH", "H")
EDGE = 2.5              # mm, body of a fitted part to the edge of the board: terms of the assembly service, DFM 3, read 2026-12-25
TOOLING = 1.152         # mm, hole without plating; solder mask 0.148 mm wider all round: help/article/47, read 2026-12-25
MASK = 0.148
EDGE_RAILS = 0.3        # mm, the same with rails: help/article/pcb-assembly-faqs-part-2, question 14, read 2026-12-27
HOLE_GAP = 0.28         # mm, PCBWay's limit, taken here too as the careful value; JLCPCB publishes its own in capabilities/pcb-capabilities
PADS_APART = 0.65       # mm, more than this between a pad of ours and JLCPCB's means another package


# ---- parts data ----
def fetch(url):
    """With curl, part of macOS and Windows: easyeda.com refuses Python's own client. Only part numbers leave this computer."""
    r = subprocess.run(["curl", "-sS", "--fail", "--max-time", "30", url], capture_output=True)
    if r.returncode:
        raise RuntimeError(f"{url}: {r.stderr.decode(errors='replace').strip()}")
    return json.loads(r.stdout.decode("utf-8"))


def kept(folder, get=fetch, pause=6):
    """fetch() that keeps each drawing of a part in a folder and never asks for it twice: the server refuses (403) after some dozens of quick requests."""
    folder = Path(folder)

    def ask(url):
        if "easyeda.com" not in url:
            return get(url)
        file = folder / f"{url.split('/products/')[1].split('/')[0]}.json"
        if not file.exists():
            time.sleep(pause)
            answer = get(url)
            folder.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(answer, ensure_ascii=False), encoding="utf-8")
        return json.loads(file.read_text(encoding="utf-8"))
    return ask


def search(words, limit=100, get=fetch):
    """The index's answers, the exact part number first: the index itself puts it anywhere, BZT52C12-7-F for example at place 57."""
    found = get("https://jlcsearch.tscircuit.com/api/search?" + urllib.parse.urlencode({"q": words, "limit": limit, "full": "true"}))["components"]
    return sorted(found, key=lambda c: c["mfr"].lower() != words.lower())


def drawing(component):
    """(name, package, [[pin, x, y]] in mm with y up, {pin: name}) from EasyEDA's answer for one part."""
    e = component["result"]
    detail, head = e["packageDetail"], e["packageDetail"]["dataStr"]["head"]
    x0, y0 = float(head["x"]), float(head["y"])
    pads = [[q[8], round((float(q[2]) - x0) * .254, 3), round(-(float(q[3]) - y0) * .254, 3)] for q in (s.split("~") for s in detail["dataStr"]["shape"]) if q[0] == "PAD"]
    pins = {g[0].split("~")[3]: g[3].split("~")[4] for g in (s.split("^^") for s in e["dataStr"]["shape"] if s.startswith("P~"))}
    return e["title"], detail["title"], pads, pins


def library(table, out, get=fetch):
    """Everything about the parts of parts.csv in one file. Refuses a row whose part is not what the row says."""
    rows, found, wrong = list(csv.DictReader(Path(table).read_text(encoding="utf-8").splitlines())), {}, []
    for r in rows:
        code, like, row = r["JLCPCB"], r.get("Drawing"), r.get("Value") or r["Schematic part"]
        answer = get(f"https://easyeda.com/api/products/{like or code}/components?version=6.4.19.5")
        if not answer.get("result"):
            wrong.append(f"{row}: {like or code} has no drawing in the library; name a part in the same package under Drawing")
            continue
        name, body, pads, pins = drawing(answer)
        name = name.removesuffix(f"_{like or code}")
        hit = [c for c in search(r["Part number"], get=get) if c["lcsc"] == int(code[1:] or 0)]
        if like and not hit:
            if like == code and name != r["Part number"]:
                wrong.append(f"{row}: {code} is {name}, wanted {r['Part number']}")
            if not r["Must say"]:
                wrong.append(f"{row}: not at JLCPCB, so its values must be in the table (from its data sheet)")
            found[code or r["Part number"]] = dict(part=r["Part number"], description=r["Must say"].replace("|", " "), stock=0, price_usd=None, basic=False, preferred=False,
                                                   package=body, drawing_of=name, pads_y_up_mm=pads, pin_names=pins)
            continue
        if not hit:
            wrong.append(f"{row}: {code} is not in the index under {r['Part number']}")
            continue
        h = hit[0]
        missing = [w for w in r["Must say"].split("|") if w and w not in h["description"]]
        if h["mfr"] != r["Part number"] or like in (None, "", code) and name != h["mfr"] or missing:
            wrong.append(f"{row}: {code} is {h['mfr']} / {name}, wanted {r['Part number']}; not in its description: {missing or 'nothing'}")
        found[code] = dict(part=h["mfr"], index_name=h["mfr"], description=h["description"], stock=h["stock"], price_usd=h["price"], basic=bool(h.get("is_basic")), preferred=bool(h.get("is_preferred")),
                           package=body, pads_y_up_mm=pads, pin_names=pins)
    if wrong:
        raise ValueError("; ".join(wrong))
    Path(out).write_text(json.dumps({"_read": str(date.today()), **found}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return found


# ---- the order ----
class Order:
    def __init__(self, path):
        path = Path(path).resolve()
        d = json.loads(path.read_text(encoding="utf-8"))
        at = lambda k: (path.parent / d[k]).resolve()  # noqa: E731
        self.name, self.title, self.board, self.schematic = d["name"], d["title"], at("board"), at("schematic")
        self.checked = at("checked") if "checked" in d else None
        rows = list(csv.DictReader(at("parts").open(encoding="utf-8")))
        self.bom, self.listed = at("bom") if "bom" in d else None, {}
        self.table = {r["Schematic part" if self.bom else "Value"]: r for r in rows}
        if len(self.table) != len(rows):
            raise ValueError("Two rows for the same thing in the parts table")
        for r in csv.DictReader(self.bom.open(encoding="utf-8-sig")) if self.bom else []:
            self.listed.update({ref: r for ref in r["References"].split()})
        self.assembly, self.boards, self.same_as = d.get("assembly", "economic"), d.get("boards", 2), d.get("same_as", {})
        if self.assembly not in ("economic", "standard"):
            raise ValueError("assembly: economic or standard")
        self.library = {k: v for k, v in json.loads(at("library").read_text(encoding="utf-8")).items() if k != "_read"}
        self.by_hand, self.not_parts, self.banded = d.get("by_hand", {}), tuple(d.get("not_parts", NOT_PARTS)), d.get("banded", [])
        self.their_pins = d.get("their_pins", {})
        self.pin_names, self.pin_aliases = d.get("pin_names", {}), d.get("pin_aliases", {})

    def row(self, ref, value):
        """The line of the parts table for one part of the board."""
        key = self.listed.get(ref, {}).get("MPN") if self.bom else value
        if key not in self.table:
            raise ValueError(f"{ref}: no row for {key!r} in the parts table")
        return self.table[key]

    def is_part(self, ref):
        return not re.match(rf"({'|'.join(map(re.escape, self.not_parts))})\d*$", ref)


RULES = r"""
import json, math, sys, pcbnew as p
b = p.LoadBoard(sys.argv[1]); hand = set(json.loads(sys.argv[3])); mm = p.ToMM; E = b.GetBoardEdgesBoundingBox()
line = max((d.GetWidth() for d in b.GetDrawings() if d.GetLayer() == p.Edge_Cuts), default=0) // 2
L, T, R, B = E.GetLeft() + line, E.GetTop() + line, E.GetRight() - line, E.GetBottom() - line
at = lambda q: [round(mm(q.x - L), 2), round(mm(B - q.y), 2)]; layers = list(b.GetEnabledLayers().CuStack())
edge, bottom, inpad = {}, [], []; vias = [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]; tracks = [t for t in b.GetTracks() if t.GetClass() != "PCB_VIA"]
for f in b.GetFootprints():
    r = f.GetReference(); g = [g for g in f.GraphicalItems() if g.GetClass() == "PCB_SHAPE" and g.GetLayer() in (p.F_Fab, p.B_Fab)]
    if f.IsDNP() or f.IsBoardOnly() or r in hand or not any(q.GetNumber() for q in f.Pads()) or f.IsExcludedFromPosFiles(): continue
    if f.IsFlipped(): bottom.append(r)
    for q in f.Pads():
        if q.GetAttribute() == p.PAD_ATTRIB_SMD:
            l = p.B_Cu if f.IsFlipped() else p.F_Cu
            if any(q.GetEffectiveShape(l).Collide(p.SHAPE_CIRCLE(v.GetPosition(), v.GetDrillValue() // 2), p.FromMM(.15)) for v in vias): inpad.append(r + "." + q.GetNumber())
    if g:
        x = []
        for s in g:
            q, w = s.GetBoundingBox(), s.GetWidth() // 2; x.append((q.GetLeft() + w - L, q.GetTop() + w - T, R - q.GetRight() + w, B - q.GetBottom() + w))
        edge[r] = round(mm(min(min(k) for k in x)), 2)
    else: edge[r] = None
holes = []
for f in b.GetFootprints():
    for q in f.Pads():
        if q.GetAttribute() != p.PAD_ATTRIB_NPTH or abs(mm(q.GetDrillSize().x) - 1.152) > .002: continue
        c = p.SHAPE_CIRCLE(q.GetPosition(), q.GetDrillSize().x // 2); near = [mm(o.GetEffectiveShape(l).GetClearance(c)) for l in layers for o in [*tracks, *vias, *[k for h in b.GetFootprints() for k in h.Pads() if k.GetNumber()]] if o.IsOnLayer(l)]
        fill = [mm(math.sqrt(z.GetFilledPolysList(l).SquaredDistance(q.GetPosition()))) - mm(q.GetDrillSize().x) / 2 for z in b.Zones() if not z.GetIsRuleArea() for l in z.GetLayerSet().Seq() if z.GetFilledPolysList(l).OutlineCount()]
        holes.append(dict(at=at(q.GetPosition()), mask=round(mm(q.GetSolderMaskExpansion(p.F_Mask)), 3), to_copper=round(min(near + fill, default=99), 2)))
json.dump(dict(size=[round(mm(R - L), 2), round(mm(B - T), 2)], layers=len(layers), body_to_edge=edge, on_the_bottom=bottom, via_in_pad=sorted(inpad), tooling=holes), open(sys.argv[2], "w"))
"""


def in_kicad(script, *argv):
    """Run a script in KiCad's own Python; it writes its result to the path that is its second argument."""
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "s.py").write_text(script, encoding="utf-8")
        r = subprocess.run([str(host.python(KiCad(log=LOG).executable)), "-B", str(Path(t) / "s.py"), str(argv[0]), str(Path(t) / "o.json"), *argv[1:]], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr[-1500:])
        return json.loads((Path(t) / "o.json").read_text(encoding="utf-8"))


def rules(order):
    """(facts, problems): what JLCPCB asks of a board that it assembles. Distances to the edge take the board as a rectangle."""
    f = in_kicad(RULES, order.board, json.dumps([*order.by_hand]))
    least, close = hole_gaps(holes(order.board), HOLE_GAP)
    f["smallest_hole_gap"] = round(least, 3)
    rails = order.assembly == "standard"
    need = EDGE_RAILS if rails else EDGE
    f["closer_than_2.5_mm_to_the_edge"] = {r: d for r, d in sorted(f["body_to_edge"].items(), key=lambda x: x[1] or 0) if d is not None and d < EDGE}
    bad = [f"{r}: body {d} mm from the edge, {need} needed" for r, d in f["body_to_edge"].items() if d is not None and d < need]
    bad += [f"{r}: no body drawn (F.Fab), distance to the edge unknown" for r, d in f["body_to_edge"].items() if d is None]
    bad += [f"{r}: on the bottom side, which this tool does not cover" for r in f["on_the_bottom"]] + [f"{r}: via hole in or closer than 0.15 mm to the solder pad" for r in f["via_in_pad"]]
    bad += [f"holes {g:.3f} mm apart at ({p[0]:g}, {p[1]:g}) and ({q[0]:g}, {q[1]:g})" for g, p, q in close]
    t, (w, h) = f["tooling"], f["size"]
    if rails:
        pass                                                # JLCPCB puts them into the rails
    elif len(t) not in (2, 3):
        bad.append(f"{len(t)} tooling holes; 2 or 3 needed, {TOOLING} mm, not plated, or JLCPCB adds its own where it likes")
    elif not any((a["at"][0] - w / 2) * (b["at"][0] - w / 2) < 0 and (a["at"][1] - h / 2) * (b["at"][1] - h / 2) < 0 for a in t for b in t):
        bad.append("tooling holes not in opposite corners")
    bad += [f"tooling hole {q['at']}: mask {q['mask']} mm wider, {MASK} needed" for q in t if abs(q["mask"] - MASK) > .001] + [f"tooling hole {q['at']}: copper {q['to_copper']} mm away" for q in t if q["to_copper"] < .2]
    return f, bad


def place(ours, theirs):
    """ours: {pin: (x, y)} on the board, theirs: {pin: (x, y)} in JLCPCB's drawing, both y up -> rotation, middle, largest distance between two
    pads that belong together, the same for the next best turn."""
    best = []
    for r in (0, 90, 180, 270):
        c, s = round(math.cos(math.radians(r))), round(math.sin(math.radians(r)))
        t = {k: (c * x - s * y, s * x + c * y) for k, (x, y) in theirs.items()}
        m = [sum(ours[k][i] - t[k][i] for k in t) / len(t) for i in (0, 1)]
        best.append((max(math.dist(ours[k], (t[k][0] + m[0], t[k][1] + m[1])) for k in t), r, m))
    best.sort()
    return best[0][1], best[0][2], best[0][0], best[1][0]


def without_paste(text, refs):
    """The text of a board file whose parts `refs` have no solder paste."""
    def bare(m):
        ref = re.search(r'\(property "Reference" "([^"]+)"', m[0])
        return m[0].replace(' "F.Paste"', "") if ref and ref[1] in refs else m[0]
    return re.sub(r"\n\t\(footprint .*?\n\t\)", bare, text, flags=re.S)


def plot(board, folder, layers):
    tool = KiCad(log=LOG)
    r = command([tool.executable, "pcb", "export", "gerbers", "--layers", ",".join(layers), "--subtract-soldermask", "--no-netlist", "--use-drill-file-origin", "--output", f"{folder}/", board], LOG, timeout=300)
    if r.returncode:
        raise RuntimeError(r.stderr[-1500:])


def files(order, out):
    out = Path(out).resolve()
    if out.exists():
        raise ValueError("Never overwrite an order folder: give a new one")
    mark = fingerprint(order.board)
    if order.checked and mark["sha256"] != json.loads(order.checked.read_text(encoding="utf-8"))["board"]["sha256"]:
        raise ValueError("This is not the board that was checked")
    facts, bad = rules(order)
    if bad:
        raise ValueError("The board does not follow JLCPCB's assembly rules: " + "; ".join(bad))
    dump = DUMP.replace("pads=[[at(p.GetPosition()),", "pins={p.GetNumber(): at(p.GetPosition()) for p in sorted(pads, key=lambda p: p.GetSize().x * p.GetSize().y)}, ends={p.GetNumber(): p.GetPinFunction()[:1] for p in pads}, pads=[[at(p.GetPosition()),")
    parts = {p["ref"]: p for p in in_kicad(dump, order.board) if order.is_part(p["ref"])}
    if set(order.by_hand) - set(parts):
        raise ValueError(f"by_hand names parts that the board does not have: {sorted(set(order.by_hand) - set(parts))}")
    empty = sorted((r for r, p in parts.items() if p["dnp"]), key=natural)
    fitted = sorted((r for r in parts if r not in order.by_hand and r not in empty), key=natural)
    through = [r for r in fitted if not parts[r]["smd"]]
    if through:
        raise ValueError(f"Parts with pins through the board: {through}. JLCPCB can solder them for a fee, this tool does not cover it: put them under by_hand")

    # the two lists
    cpl, log, groups = [], [], {}
    for r in fitted:
        p = parts[r]
        row = order.row(r, p["value"])
        code = row["JLCPCB"] or row["Part number"]
        part = order.library[code]
        ours = order.their_pins.get(r, {})
        theirs = {ours.get(k, k): (x, y) for k, x, y in part["pads_y_up_mm"]}
        if part["part"] != row["Part number"] or set(theirs) != set(p["pins"]):
            raise ValueError(f"{r}: {row['JLCPCB']} is {part['part']} with the pins {sorted(theirs)}; the board has {sorted(p['pins'])}")
        ends = {k: v.replace("C", "K") for k, v in part["pin_names"].items()}               # a diode's band: C or K there, K here
        if set(ends.values()) == {"A", "K"} == set(p["ends"].values()) and ends != p["ends"]:
            raise ValueError(f"{r}: {code} counts its two ends the other way round: {part['pin_names']}")
        turn, mid, off, other = place(p["pins"], theirs)
        if off > PADS_APART or other < 2 * off + .3:
            raise ValueError(f"{r}: JLCPCB's drawing does not fit our pads ({off:.2f} mm apart, next best turn {other:.2f} mm)")
        cpl.append([r, f"{mid[0]:.4f}mm", f"{mid[1]:.4f}mm", "Top", turn])
        groups.setdefault(code if order.bom else p["value"], []).append(r)
        log.append(dict(part=r, jlcpcb=code, kicad_rotation=p["rotation"], jlcpcb_rotation=turn, middle_moved_mm=round(math.dist(mid, p["anchor"]), 3), pads_apart_mm=round(off, 2), next_best_turn_mm=round(other, 2)))
    bom, short = [], []
    for rs in sorted(groups.values(), key=lambda x: natural(x[0])):
        value, row = parts[rs[0]]["value"], order.row(rs[0], parts[rs[0]]["value"])
        bom.append([f"{value.split(',')[0]} {row['Part number']}" if row["JLCPCB"] else row["Part number"], ",".join(rs), package(parts[rs[0]]["footprint"]), row["JLCPCB"]])
        have = order.library[row["JLCPCB"] or row["Part number"]].get("stock")
        if have is not None and have < len(rs) * order.boards:
            short.append(dict(parts=rs, number=row["Part number"], jlcpcb=row["JLCPCB"], stock=have, needed=len(rs) * order.boards))

    # Gerbers and drill files
    g = out / "gerber"
    g.mkdir(parents=True)
    (out / "validation").mkdir()
    inner = [f"In{i}.Cu" for i in range(1, facts["layers"] - 1)]
    plot(order.board, g, ["F.Cu", *inner, "B.Cu", "F.Mask", "B.Mask", "F.Paste", "F.Silkscreen", "Edge.Cuts"])
    tool = KiCad(log=LOG)
    r = command([tool.executable, "pcb", "export", "drill", "--format", "excellon", "--excellon-units", "mm", "--excellon-separate-th", "--drill-origin", "plot", "--output", f"{g}/", order.board], LOG, timeout=300)
    if r.returncode:
        raise RuntimeError(r.stderr[-1500:])
    with tempfile.TemporaryDirectory() as t:                # the paste layer again, from a copy of the board
        copy = Path(t) / order.board.name
        copy.write_text(without_paste(order.board.read_text(encoding="utf-8"), {*order.by_hand, *empty}), encoding="utf-8")
        plot(copy, t, ["F.Paste"])
        next(g.glob("*.gtp")).write_bytes(next(Path(t).glob("*.gtp")).read_bytes())
    for f in g.glob("*.gbrjob"):
        f.unlink()
    if len(list(g.iterdir())) != facts["layers"] + 7:
        raise RuntimeError(f"Unexpected files: {sorted(f.name for f in g.iterdir())}")
    same = compared(g, order.board, len(inner), order.by_hand)

    for name, head, rows in ((f"{order.name}-bom.csv", ["Comment", "Designator", "Footprint", "JLCPCB Part #"], bom), (f"{order.name}-cpl.csv", ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"], cpl)):
        with open(out / name, "w", newline="", encoding="utf-8") as s:
            csv.writer(s).writerows([head, *rows])
    (out / "validation/placement.json").write_text(json.dumps(log, indent=1) + "\n", encoding="utf-8")
    (out / f"{order.name}-assembly.svg").write_text(picture(order, list(parts.values()), facts["size"], empty, len(fitted), [r for s in short for r in s["parts"]]), encoding="utf-8")
    with zipfile.ZipFile(out / f"{order.name}-gerbers.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(g.iterdir()):
            z.write(f, f.name)
    report = dict(board=mark, gerbers_against_board=same, rules=facts, fitted_by_jlcpcb=len(fitted), kinds=len(bom), kinds_with_loading_fee=sum(not (p["basic"] or p["preferred"]) for b in bom for p in [order.library[b[3] or b[0]]]), assembly=order.assembly, boards=order.boards, not_enough_in_stock=short,
                  by_hand=order.by_hand, stay_empty=empty, zip=sorted(f.name for f in g.iterdir()), manufacturing_approved=False)
    (out / "validation/report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    return report


def margin(board):
    """The board's own setting: mm that the solder mask opens round a pad."""
    return float(re.search(r"\(pad_to_mask_clearance ([\d.]+)\)", Path(board).read_text(encoding="utf-8"))[1])


def compared(gerber, board, inner, by_hand=()):
    """The finished files read with another program and compared with the board: gerbonara if it is there, else gerber_read.py, which also looks at mask, paste and print."""
    from . import gerber_check
    names = {"F_Cu": ".gtl", **{f"In{i}_Cu": f".g{i}" for i in range(1, inner + 1)}, "B_Cu": ".gbl", "F_Mask": ".gts", "B_Mask": ".gbs", "F_Paste": ".gtp", "F_Silkscreen": ".gto", "Edge_Cuts": ".gm1"}
    with tempfile.TemporaryDirectory() as t:
        for k, e in names.items():
            (Path(t) / f"b-{k}.gbr").write_bytes(next(gerber.glob(f"*{e}")).read_bytes())
        for f in gerber.glob("*.drl"):
            (Path(t) / f.name).write_bytes(f.read_bytes())
        try:
            r = gerber_check.compare(Path(t), board)
        except ImportError:
            tool, out = Path(__file__).with_name("gerber_compare.py"), Path(t) / "report.json"
            done = subprocess.run([str(host.python(KiCad(log=LOG).executable)), "-B", str(tool), t, str(board), str(out), str(margin(board)), ",".join(by_hand)], capture_output=True, text=True)
            if done.returncode:
                raise RuntimeError(done.stderr[-1500:])
            r = dict(json.loads(out.read_text(encoding="utf-8")), read_with="tools/pcb/gerber_read.py")
    if not r["passed"]:
        raise RuntimeError(f"The Gerbers differ from the board: {r}")
    return r


def picture(order, parts, size, empty, fitted, short=()):
    """One page: what JLCPCB fits (black), what is soldered by hand (blue), what stays empty (red); pin 1 or the band of every part that has one."""
    k, m = 11, 14                                           # points for each mm; border
    xy = lambda p: (round(m + k * p[0], 1), round(top + k * (size[1] - p[1]), 1))  # noqa: E731
    text = lambda s: s.replace("&", "&amp;").replace("<", "&lt;")  # noqa: E731
    top = 89 if short else 76
    w, h = 2 * m + k * size[0], top + 14 + k * size[1]
    names = lambda x: ", ".join(sorted(x, key=natural)) or "none"  # noqa: E731
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" font-family="Helvetica, Arial, sans-serif"><rect width="{w:.0f}" height="{h:.0f}" fill="#fff"/>',
           f'<text x="{m}" y="24" font-size="18" font-weight="bold">{text(order.title)}</text>']
    for i, (line, colour) in enumerate(((f"Black: fitted by JLCPCB, {fitted} parts. Red dot: pin 1. K: cathode, the end with the band.", "#000"), (f"Blue: {names(order.by_hand)}. Soldered by hand, not for JLCPCB.", "#0040c8"), (f"Red: {names(empty)}. Stay empty.", "#c00000"), *([(f"Orange: {names(short)}. Fitted by JLCPCB, but not enough in stock: buy first.", "#b35900")] if short else []))):
        out.append(f'<text x="{m}" y="{40 + 13 * i}" font-size="11.5" fill="{colour}">{text(line)}</text>')
    out.append(f'<rect x="{m}" y="{top}" width="{k * size[0]}" height="{k * size[1]}" fill="none" stroke="#000" stroke-width="1.5"/>')
    colour = lambda p: "#0040c8" if p["ref"] in order.by_hand else "#c00000" if p["ref"] in empty else "#b35900" if p["ref"] in short else "#000"  # noqa: E731
    for p in parts:
        out += [f'<polygon points="{" ".join("%s,%s" % xy(q) for q in ring)}" fill="#ccd6e0"/>' for _, ring in p["pads"]]
        out.append(f'<path d="{" ".join("M%s,%sL%s,%s" % (*xy(a), *xy(b)) for a, b in p["body"])}" stroke="{colour(p)}" stroke-width=".8" fill="none"/>')
    for p in parts:
        q = [q for line in p["body"] for q in line] or [c for _, c in [(0, p["mid"])]]
        lo, hi = ([f(v[i] for v in q) for i in (0, 1)] for f in (min, max))
        a, b = hi[0] - lo[0], hi[1] - lo[1]
        x, y = xy(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2))
        f = max(5, min(15, .92 * k * max(a, b) / (.62 * len(p["ref"])), .95 * k * min(a, b)))
        turn = f' transform="rotate(-90 {x} {y})"' if b > 1.3 * a else ""
        for ink in ('fill="#fff" stroke="#fff" stroke-width="2.5"', f'fill="{colour(p)}"'):         # twice: not every viewer knows paint-order
            out.append(f'<text x="{x}" y="{y}"{turn} font-size="{f:.1f}" font-weight="bold" text-anchor="middle" dominant-baseline="central" {ink}>{text(p["ref"])}</text>')
        x, y = xy(p["pad1"])
        if p["ref"] in order.banded:
            out.append(f'<text x="{x}" y="{y}" font-size="9" font-weight="bold" text-anchor="middle" dominant-baseline="central" fill="#c00000">K</text>')
        elif len(p["pads"]) > 2 or not p["smd"]:
            out.append(f'<circle cx="{x}" cy="{y}" r="2.6" fill="#c00000"/>')
    return "\n".join([*out, "</svg>\n"])


def main():
    a = argparse.ArgumentParser(prog="python -m tools.pcb.jlcpcb", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = a.add_subparsers(dest="what", required=True)
    s.add_parser("search").add_argument("words", nargs="+")
    for name, args in (("library", ("table", "out")), ("board", ("order",)), ("files", ("order", "out"))):
        p = s.add_parser(name)
        for x in args:
            p.add_argument(x)
    a = a.parse_args()
    if a.what == "search":
        for c in search(" ".join(a.words))[:20]:
            print(f"C{c['lcsc']}  {c['mfr']}  {c['package']}  stock {c['stock']}  ${c['price']}  {'basic' if c.get('is_basic') else 'preferred' if c.get('is_preferred') else 'loading fee'}  {c['description'][:150]}")
    elif a.what == "library":
        for code, p in library(a.table, a.out, kept(Path(a.out).with_name("easyeda"))).items():
            print(f"{code}  {p['part']}  stock {p['stock']}  ${p['price_usd']}  {'basic' if p['basic'] else 'preferred' if p['preferred'] else 'loading fee'}  {p['package']}")
    elif a.what == "board":
        facts, bad = rules(Order(a.order))
        print(json.dumps(facts, indent=1))
        print("\n".join(["PROBLEMS:", *bad]) if bad else "No problem found")
        raise SystemExit(bool(bad))
    else:
        r = files(Order(a.order), a.out)
        print(json.dumps({k: v for k, v in r.items() if k != "rules"}, indent=1))
        print(f"Now: python -m tools.pcb.jlcpcb_check {a.order} {a.out}")


if __name__ == "__main__":
    main()
