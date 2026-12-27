"""What is lost if one via of a routed board is open? Opens each via in turn and lists the pads that are then cut off.

    python -m tools.pcb.single_vias <board.kicad_pcb> [--nets REGEX] [--pads REF.PIN ...] [--json FILE]

One bad via can take away a chip's supply, a regulator's feedback or the ground of a protection part, and ERC, DRC and a test of the working
board all miss it. This tool only lists; the engineer decides which of them need a second via (docs/engineering-standards.md, "Board Layout").
  --nets   only nets whose whole name matches, with or without the sheet path KiCad puts in front ("/Excitation_Pos/EXP_PGFB"), e.g.
           "VIN.*|.*_3V3|EX[PN]_PGFB". The nets looked at are printed: read that list. Without --nets all nets are looked at, signals too.
  --pads   only vias whose loss cuts off one of these pads, e.g. U14.9 D1.1. Useful on ground, where most vias carry one pad.
Tracks, pads and the SAVED zone fills count as copper: fill the zones first. A net that is not in one piece is refused: route it first.
Of the two sides, the one with fewer pads is listed. Needs shapely. Changes nothing in the board.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

from tools.kicad_cli import KiCad, host

LOG = "logs/pcb-layout.jsonl"
TOUCH = 1e-3   # mm

# Run by KiCad's own Python: the copper of the board, in mm.
DUMP = r"""
import json, sys, pcbnew as p
b = p.LoadBoard(sys.argv[1]); mm = lambda v: round(v / 1e6, 4); out = {"pads": [], "tracks": [], "vias": [], "fills": []}
layers = [l for l in b.GetEnabledLayers().CuStack()]; name = b.GetLayerName
ring = lambda c: [[mm(c.CPoint(i).x), mm(c.CPoint(i).y)] for i in range(c.PointCount())]
at = lambda v: [mm(v.x), mm(v.y)]
for f in b.GetFootprints():
    for q in f.Pads():
        on = [l for l in layers if q.IsOnLayer(l)]
        if not on: continue
        s = p.SHAPE_POLY_SET(); q.TransformShapeToPolygon(s, on[0], 0, 5000, p.ERROR_OUTSIDE)
        if s.OutlineCount(): out["pads"].append({"pad": f.GetReference() + "." + q.GetNumber(), "net": q.GetNetname(), "layers": [name(l) for l in on], "poly": ring(s.Outline(0))})
for t in b.GetTracks():
    if t.GetClass() == "PCB_VIA":
        on = [l for l in layers if t.IsOnLayer(l)]
        out["vias"].append({"net": t.GetNetname(), "at": at(t.GetPosition()), "layers": [name(l) for l in on], "size": mm(min(t.GetWidth(l) for l in on))})
    else:
        s = p.SHAPE_POLY_SET(); t.TransformShapeToPolygon(s, t.GetLayer(), 0, 5000, p.ERROR_INSIDE)
        out["tracks"].append({"net": t.GetNetname(), "layers": [t.GetLayerName()], "poly": ring(s.Outline(0))})
for z in b.Zones():
    if z.GetIsRuleArea(): continue
    for l in layers:
        if not z.IsOnLayer(l): continue
        s = z.GetFilledPolysList(l)
        for i in range(s.OutlineCount()):
            out["fills"].append({"net": z.GetNetname(), "layers": [name(l)], "poly": ring(s.Outline(i)), "holes": [ring(s.Hole(i, k)) for k in range(s.HoleCount(i))]})
json.dump(out, open(sys.argv[2], "w"))
"""


def copper(pcb):
    """Pads, tracks, vias and zone fills of a board file."""
    with tempfile.TemporaryDirectory() as tmp:
        script, table = Path(tmp) / "dump.py", Path(tmp) / "copper.json"
        script.write_text(DUMP, encoding="utf-8")
        r = subprocess.run([str(host.python(KiCad(log=LOG).executable)), str(script), str(pcb), str(table)], capture_output=True, text=True)
        if r.returncode or not table.exists():
            raise RuntimeError(r.stderr[-1500:])
        return json.loads(table.read_text(encoding="utf-8"))


def net_shapes(board, net):
    """[(kind, name, layers, shape)] of a net's copper."""
    from shapely.geometry import Point, Polygon
    out = [("pad", q["pad"], set(q["layers"]), Polygon(q["poly"]).buffer(0)) for q in board["pads"] if q["net"] == net]
    out += [("track", None, set(t["layers"]), Polygon(t["poly"]).buffer(0)) for t in board["tracks"] if t["net"] == net]
    out += [("fill", None, set(f["layers"]), Polygon(f["poly"], f["holes"]).buffer(0)) for f in board["fills"] if f["net"] == net]
    return out + [("via", tuple(v["at"]), set(v["layers"]), Point(v["at"]).buffer(v["size"] / 2)) for v in board["vias"] if v["net"] == net]


def neighbours(shapes):
    """For each shape, the shapes that touch it on a common layer."""
    from shapely.strtree import STRtree
    tree, near = STRtree([s[3] for s in shapes]), [set() for _ in shapes]
    for i, (_, _, layers, shape) in enumerate(shapes):
        for j in map(int, tree.query(shape.buffer(TOUCH))):
            if j != i and layers & shapes[j][2] and shape.distance(shapes[j][3]) < TOUCH:
                near[i].add(j)
                near[j].add(i)
    return near


def islands(shapes, near, without=None):
    """Pads in each separate piece of the net, fewest first."""
    left, out = set(range(len(shapes))) - {without}, []
    while left:
        todo = [left.pop()]
        piece = set(todo)
        while todo:
            for j in near[todo.pop()] & left:
                left.discard(j)
                piece.add(j)
                todo.append(j)
        out.append(sorted(shapes[i][1] for i in piece if shapes[i][0] == "pad"))
    return sorted((p for p in out if p), key=len)


def nets_with_vias(board, nets=None):
    every = {v["net"] for v in board["vias"]} - {""}
    return sorted(n for n in every if nets is None or re.fullmatch(nets, n) or re.fullmatch(nets, n.rsplit("/", 1)[-1]))


def single_vias(board, nets=None, pads=()):
    """{(net, x, y): pads cut off when that via is open}. nets: regular expression, see above; pads: list only vias that cut off one of these."""
    known = {q["pad"] for q in board["pads"]}
    if set(pads) - known:
        raise ValueError(f"No such pad: {sorted(set(pads) - known)}")
    names = nets_with_vias(board, nets)
    if not names:
        raise ValueError("No net with a via matches")
    out = {}
    for net in names:
        shapes = net_shapes(board, net)
        near = neighbours(shapes)
        whole = islands(shapes, near)
        if len(whole) > 1:
            raise ValueError(f"{net} is not in one piece (is it routed, are the zones filled?): {whole[:-1]}")
        for i, (kind, at, _, _) in enumerate(shapes):
            if kind != "via":
                continue
            lost = sorted(sum(islands(shapes, near, i)[:-1], []))
            if lost and (not pads or set(pads) & set(lost)):
                out[(net, *at)] = lost
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("board")
    p.add_argument("--nets")
    p.add_argument("--pads", nargs="+", default=[])
    p.add_argument("--json")
    a = p.parse_args()
    board = copper(a.board)
    found = single_vias(board, a.nets, a.pads)
    names = nets_with_vias(board, a.nets)
    looked = sum(v["net"] in names for v in board["vias"])
    if a.nets:
        print(f"Nets: {' '.join(names)}")
    print(f"{looked} vias opened one at a time; {len(found)} of them cut something off" + (f" that includes {' or '.join(a.pads)}" if a.pads else ""))
    for (net, x, y), lost in sorted(found.items(), key=lambda q: (-len(q[1]), q[0])):
        print(f"{net:16s} ({x:.2f}, {y:.2f})  {len(lost):3d}  {' '.join(lost)[:200]}")
    if a.json:
        Path(a.json).write_text(json.dumps([{"net": k[0], "at": k[1:], "cut_off": v} for k, v in sorted(found.items())], indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
