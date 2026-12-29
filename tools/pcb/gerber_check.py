"""Compare finished Gerber and drill files with a board file, copper by copper and hole by hole.

    python -m tools.pcb.gerber_check <gerber_folder> <reference.kicad_pcb> <report.json>

The Gerbers are read with gerbonara, not with KiCad; the reference is the board that was checked and reviewed. Both become polygons with
the lower left corner of the outline as origin. A layer passes when no spot thicker than 20 um differs. Needs gerbonara and shapely.
"""
import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile

from tools.kicad_cli import KiCad, host

DUMP = r"""
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); L = {"F_Cu": pcbnew.F_Cu, "In1_Cu": pcbnew.In1_Cu, "In2_Cu": pcbnew.In2_Cu, "B_Cu": pcbnew.B_Cu}
e = pcbnew.SHAPE_POLY_SET(); b.GetBoardPolygonOutlines(e, False); x0, y0 = e.BBox().GetLeft(), e.BBox().GetBottom()
def rings(s):
    out = []
    for i in range(s.OutlineCount()):
        o = s.Outline(i); pt = lambda c: [[(c.CPoint(k).x - x0) / 1e6, (y0 - c.CPoint(k).y) / 1e6] for k in range(c.PointCount())]
        out.append([pt(o), [pt(s.Hole(i, h)) for h in range(s.HoleCount(i))]])
    return out
D = {"outline": rings(e), "copper": {}, "holes": []}
for n, l in L.items():
    q = []
    for z in b.Zones():
        if not z.GetIsRuleArea() and z.IsOnLayer(l): q += rings(z.GetFilledPolysList(l))
    items = [t for t in b.GetTracks() if t.IsOnLayer(l) and (t.Type() != pcbnew.PCB_VIA_T or t.FlashLayer(l))]
    items += [p for f in b.GetFootprints() for p in f.Pads() if p.IsOnLayer(l) and p.FlashLayer(l)]
    for t in items:
        s = pcbnew.SHAPE_POLY_SET(); t.TransformShapeToPolygon(s, l, 0, 2000, pcbnew.ERROR_INSIDE); q += rings(s)
    D["copper"][n] = q
xy = lambda p: [round((p.x - x0) / 1e6, 3), round((y0 - p.y) / 1e6, 3)]
for t in b.GetTracks():
    if t.Type() == pcbnew.PCB_VIA_T: D["holes"].append([xy(t.GetPosition()), xy(t.GetPosition()), t.GetDrillValue() / 1e6, "PTH"])
for f in b.GetFootprints():
    for p in f.Pads():
        if p.GetDrillSize().x:
            s = p.GetEffectiveHoleShape(); D["holes"].append([xy(s.GetSeg().A), xy(s.GetSeg().B), s.GetWidth() / 1e6, "NPTH" if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH else "PTH"])
json.dump(D, open(sys.argv[2], "w"))
"""


def arc_points(p, q, centre, clockwise, step=math.radians(3)):
    """Points along an arc from p to q around centre."""
    r, a, b = math.dist(p, centre), math.atan2(p[1] - centre[1], p[0] - centre[0]), math.atan2(q[1] - centre[1], q[0] - centre[0])
    if abs(math.dist(q, centre) - r) > 0.01:
        raise ValueError(f"Not an arc: radius {r:.4f} and {math.dist(q, centre):.4f}")
    turn = (a - b if clockwise else b - a) % (2 * math.pi) or 2 * math.pi
    n = max(2, math.ceil(turn / step))
    return [p] + [(centre[0] + r * math.cos(t), centre[1] + r * math.sin(t)) for k in range(1, n) for t in [a + (-turn if clockwise else turn) * k / n]] + [q]


def polygon(prim):
    """gerbonara primitive (mm) to shapely."""
    import gerbonara.graphic_primitives as gp
    from shapely.geometry import LineString, Point, Polygon, box
    if isinstance(prim, gp.Circle):
        return Point(prim.x, prim.y).buffer(prim.r, 64)
    if isinstance(prim, gp.Line):
        return LineString([(prim.x1, prim.y1), (prim.x2, prim.y2)]).buffer(prim.width / 2, 64)
    if isinstance(prim, gp.Rectangle):
        from shapely import affinity
        w, h = prim.w / 2, prim.h / 2
        return affinity.rotate(box(prim.x - w, prim.y - h, prim.x + w, prim.y + h), math.degrees(prim.rotation), origin=(prim.x, prim.y))
    if isinstance(prim, gp.ArcPoly):
        ring = []
        for p, q, arc in prim.segments:
            straight = not arc or arc[0] is None                # gerbonara 1.6 says (None, (None, None)) for a straight side
            ring += [p] if straight else arc_points(p, q, arc[1], arc[0])[:-1]
        return Polygon(ring).buffer(0)
    if isinstance(prim, gp.Arc):
        centre = (prim.cx, prim.cy)                             # absolute in gerbonara 1.6; a version that counts from the start of the arc is refused by arc_points
        return LineString(arc_points((prim.x1, prim.y1), (prim.x2, prim.y2), centre, prim.clockwise)).buffer(prim.width / 2, 32)
    raise TypeError(type(prim))


def drawn(path):
    """Everything a Gerber file draws, dark and clear in order."""
    from gerbonara import GerberFile
    from gerbonara.utils import MM
    from shapely.ops import unary_union
    done, batch, dark = None, [], True
    def close():  # noqa: E306
        nonlocal done
        if batch:
            u = unary_union(batch)
            done = (u if dark else None) if done is None else done.union(u) if dark else done.difference(u)
    for obj in GerberFile.open(path).objects:
        for prim in obj.to_primitives(MM):
            if prim.polarity_dark != dark:
                close()
                batch, dark = [], prim.polarity_dark
            batch.append(polygon(prim))
    close()
    return done


def drilled(path):
    """Every hole of a drill file as (x, y of one end, x, y of the other end, diameter), sorted. Both ends of a round hole are the same."""
    from gerbonara import ExcellonFile
    from gerbonara.utils import MM
    out = []
    for o in (o.converted(MM) for o in ExcellonFile.open(path).objects):
        slot = hasattr(o, "x1")
        out.append(hole((o.x1, o.y1) if slot else (o.x, o.y), (o.x2, o.y2) if slot else (o.x, o.y), o.tool.diameter))
    return sorted(out)


def hole(a, b, diameter):
    a, b = sorted(tuple(round(v, 3) for v in q) for q in (a, b))
    return (*a, *b, round(diameter, 3))


def same_holes(have, want, room=0.002):
    """Each hole has a partner of its own, whatever the order: rounding may sort two lists differently."""
    left = {}
    for h in want:
        left.setdefault((round(h[0]), round(h[1])), []).append(h)
    for h in have:
        near = (q for i in (-1, 0, 1) for j in (-1, 0, 1) for q in left.get((round(h[0]) + i, round(h[1]) + j), ()))
        found = next((q for q in near if max(abs(p - r) for p, r in zip(h, q)) < room), None)
        if found is None:
            return False
        left[round(found[0]), round(found[1])].remove(found)
    return not any(left.values())


def compare(gerber, reference):
    from shapely.geometry import Polygon
    from shapely.ops import unary_union
    gerber = Path(gerber)
    with tempfile.TemporaryDirectory() as tmp:
        script, data = Path(tmp) / "dump.py", Path(tmp) / "board.json"
        script.write_text(DUMP, encoding="utf-8")
        subprocess.run([str(host.python(KiCad(log="logs/pcb-layout.jsonl").executable)), str(script), str(reference), str(data)], check=True, capture_output=True)
        ref = json.loads(data.read_text())
    find = lambda end: next(gerber.glob(f"*{end}"))  # noqa: E731
    shape = lambda rows: unary_union([Polygon(o, h).buffer(0) for o, h in rows])  # noqa: E731
    out, ok = {}, True
    for name, rows in ref["copper"].items():
        a, b = drawn(find(f"-{name}.gbr")), shape(rows)
        diff = a.symmetric_difference(b)
        thick = diff.buffer(-0.01)
        out[name] = {"gerber_mm2": round(a.area, 2), "board_mm2": round(b.area, 2), "difference_mm2": round(diff.area, 3), "thicker_than_20um_mm2": round(thick.area, 6)}
        ok &= thick.is_empty
    edge = drawn(find("-Edge_Cuts.gbr"))
    box = edge.bounds
    line = (box[2] - box[0] - (max(q[0] for q in ref["outline"][0][0]))) / 2
    out["outline_mm"] = [round(box[2] - box[0] - 2 * line, 3), round(box[3] - box[1] - 2 * line, 3)]
    out["outline_origin_mm"] = [round(box[0] + line, 3), round(box[1] + line, 3)]
    ok &= max(map(abs, out["outline_origin_mm"])) < 0.002
    for kind in ("PTH", "NPTH"):
        have, want = drilled(find(f"-{kind}.drl")), sorted(hole(a, b, d) for a, b, d, k in ref["holes"] if k == kind)
        same = same_holes(have, want)
        out[kind] = {"holes": len(have), "on_board": len(want), "slots": sum(h[:2] != h[2:4] for h in have), "same": same}
        ok &= same
    out["passed"] = bool(ok)
    return out


if __name__ == "__main__":
    result = compare(sys.argv[1], sys.argv[2])
    Path(sys.argv[3]).write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
    raise SystemExit(0 if result["passed"] else 1)
