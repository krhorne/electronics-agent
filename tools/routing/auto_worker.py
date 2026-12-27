"""KiCad's own Python: reads a board for the routers and puts their result on a copy. Never writes the board it reads. Used by auto.py.

    dsn  BOARD PREPARED.kicad_pcb DESIGN.dsn RULES.json               lock the copper that is there, export for Freerouting
    ses  PREPARED.kicad_pcb DESIGN.ses OUT.kicad_pcb START.kicad_pcb  Freerouting's result, with all copper areas of START again
    job  BOARD JOB.txt RULES.json all|ground                          the job for negotiate.cpp; ground: only the vias to the ground layer
    put  BOARD ROUTED.json OUT.kicad_pcb NAMES.json                    negotiate.cpp's result
"""
import json
import math
from pathlib import Path
import sys

import pcbnew as p

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.kicad_cli import host

host.require_native(p)
mm, nm = p.ToMM, p.FromMM
LAYERS = {"F.Cu": p.F_Cu, "In2.Cu": p.In2_Cu, "B.Cu": p.B_Cu}


def load(path):
    b = p.LoadBoard(str(Path(path).resolve()))
    b.BuildConnectivity()
    return b


def save(b, path):
    b.BuildConnectivity()
    p.ZONE_FILLER(b).Fill(b.Zones())
    p.SaveBoard(str(Path(path).resolve()), b)


def class_of(net):
    return net.GetNetClassName().split(",")[0]


def dsn(board, prepared, out, rules):
    b, planes = load(board), json.loads(Path(rules).read_text())["planes"]
    for t in b.GetTracks():
        t.SetLocked(True)
    if planes:                               # without the pours, so that ground really has to reach its layer
        for z in list(b.Zones()):
            if not z.GetIsRuleArea() and not any(z.IsOnLayer(b.GetLayerID(l)) for l in planes):
                b.Delete(z)
    p.SaveBoard(str(Path(prepared).resolve()), b)
    if not p.ExportSpecctraDSN(b, str(Path(out).resolve())):
        raise SystemExit("KiCad could not export the board")


def ses(prepared, session, out, start):
    b = load(prepared)
    if not p.ImportSpecctraSES(b, str(Path(session).resolve())):
        raise SystemExit("KiCad could not read Freerouting's result")
    full, was = load(start), {}
    for t in full.GetTracks():
        was[t.m_Uuid.AsString()] = t.IsLocked()
    new = [t for t in b.GetTracks() if t.m_Uuid.AsString() not in was]
    missing = set(was) - {t.m_Uuid.AsString() for t in b.GetTracks()}
    if missing:
        raise SystemExit(f"Freerouting's result lacks {len(missing)} pieces of the copper that was there")
    added = []
    for t in new:
        q = t.Duplicate()
        q.SetLocked(False)
        q.SetNet(full.FindNet(t.GetNetname()))
        full.Add(q)
        added.append(q)
    while True:                              # loose ends of its own: it adds short stubs to lines that were finished already
        full.BuildConnectivity()
        con = full.GetConnectivity()
        loose = [t for t in added if t.GetClass() != "PCB_VIA" and con.TestTrackEndpointDangling(t, True)]
        if not loose:
            break
        for t in loose:
            added.remove(t)
            full.Delete(t)
    save(full, out)


def job(board, out, rules, what):
    b, R = load(board), json.loads(Path(rules).read_text())
    ds, s = b.GetDesignSettings(), lambda v: f"{mm(v):.4f}"
    if b.GetCopperLayerCount() != 4 or R["planes"] != ["In1.Cu"]:
        raise SystemExit("our router needs four copper layers with the ground on In1.Cu")
    if any(t.GetClass() == "PCB_ARC" for t in b.GetTracks()):
        raise SystemExit("our router cannot read curved tracks")
    ground = {z.GetNetname() for z in b.Zones() if not z.GetIsRuleArea() and z.IsOnLayer(p.In1_Cu)}
    if len(ground) != 1:
        raise SystemExit(f"our router needs one net on In1.Cu, found {sorted(ground)}")
    ground = ground.pop()
    pads = [(f"{f.GetReference()}.{q.GetNumber()}#{i}", q) for f in b.GetFootprints() for i, q in enumerate(f.Pads())
            if q.IsOnCopperLayer() or q.GetAttribute() == p.PAD_ATTRIB_NPTH]
    thru = lambda q: q.GetAttribute() in (p.PAD_ATTRIB_PTH, p.PAD_ATTRIB_NPTH)
    if any(not thru(q) and not q.IsOnLayer(p.F_Cu) for _, q in pads):
        raise SystemExit("our router needs all surface parts on the top side")
    nets, info = [], {}
    for name, q in pads:                                                      # a pin without a net gets one of its own
        key = q.GetNetname() or "NC_" + name
        if key not in info:
            info[key] = q.GetNet()
            nets.append(key)
    for t in b.GetTracks():
        if t.GetNetname() not in info:
            info[t.GetNetname()] = t.GetNet()
            nets.append(t.GetNetname())
    number, kinds, cats = {n: i for i, n in enumerate(nets)}, [], []

    def kind(width, gap):
        k = (round(mm(width), 4), round(mm(gap), 4))
        if k not in kinds:
            kinds.append(k)
        return kinds.index(k)

    lines = []
    for n in nets:
        c = info[n].GetNetClassSlow() if n in {q.GetNetname() for _, q in pads} | {t.GetNetname() for t in b.GetTracks()} and n else None
        w, g = (c.GetTrackWidth(), max(c.GetClearance(), ds.m_MinClearance)) if c else (ds.m_TrackMinWidth, ds.m_MinClearance)
        if c and (c.GetViaDiameter(), c.GetViaDrill()) != (nm(.6), nm(.3)):
            raise SystemExit("our router only makes vias of 0.6 mm with a 0.3 mm hole")
        w = max(w, ds.m_TrackMinWidth)
        k = kind(w, g)
        if mm(w) > .31 and ds.m_TrackMinWidth <= nm(.3):
            kind(nm(.3), g)                                                   # for pins under 0.45 mm
        cl = class_of(info[n]) if c else ""
        cats.append(cl) if cl not in cats else None
        may = R["layers"].get(cl, list(LAYERS))
        cost = [base if l in may else 60 for l, base in (("F.Cu", 1.2), ("In2.Cu", 2.5), ("B.Cu", 1))]
        via = 60 if may == ["F.Cu"] else 1.5
        # negotiate.cpp puts its stitching vias on a plane with STITCH in its name
        lines.append(f"net {'STITCH_GND' if n == ground else 'n%d' % number[n]} {k} {cats.index(cl)} {cost[0]} {cost[1]} {cost[2]} {via} {int(n == ground)} {round(mm(g), 4)}")
    box = p.SHAPE_POLY_SET()
    if not b.GetBoardPolygonOutlines(box, False) or box.OutlineCount() != 1:
        raise SystemExit("the board needs one closed outline")
    bb, G = box.BBox(), .1
    x0, y0 = mm(bb.GetLeft()), mm(bb.GetTop())
    x1, y1 = x0 + round(mm(bb.GetWidth()) / G) * G, y0 + round(mm(bb.GetHeight()) / G) * G
    L = [f"board {x0:.4f} {y0:.4f} {x1:.4f} {y1:.4f} {G}", "iters 60", f"hole {s(ds.m_HoleToHoleMin)}"]
    L += [f"kind {w} {g} 1 0.5" for w, g in kinds] + lines
    poly = {}
    for name, q in pads:
        ps = p.SHAPE_POLY_SET()
        q.TransformShapeToPolygon(ps, p.F_Cu, 0, nm(.002), p.ERROR_OUTSIDE)
        o = ps.Outline(0)
        L.append(f"pad {name.replace(' ', '_')} {number[q.GetNetname() or 'NC_' + name]} {int(thru(q))} {int(q.GetAttribute() == p.PAD_ATTRIB_NPTH)} {o.PointCount()} "
                 + " ".join(f"{s(o.CPoint(i).x)} {s(o.CPoint(i).y)}" for i in range(o.PointCount())))
    # the edge and the keep-out areas as rows of small rectangles; negotiate.cpp keeps half a track away from them itself
    inner = p.SHAPE_POLY_SET(box)
    inner.Deflate(max(ds.m_CopperEdgeClearance, 0), p.CORNER_STRATEGY_ROUND_ALL_CORNERS, nm(.005))
    areas = [z for z in b.Zones() if z.GetIsRuleArea()]
    routed = lambda z: any(z.IsOnLayer(l) for l in LAYERS.values())
    shut = [z.Outline() for z in areas if z.GetDoNotAllowTracks() and routed(z)]
    novia = [z.Outline() for z in areas if z.GetDoNotAllowVias() and not z.GetDoNotAllowTracks()]
    L.append(f"keep {x0} {y0} {x0} {y0}")
    step = .25
    for word, hit in (("keep", lambda q: not inner.Contains(q) or any(z.Contains(q) for z in shut)), ("novia", lambda q: any(z.Contains(q) for z in novia))):
        if word == "novia" and not novia:
            continue
        open_, done = {}, []                                                   # runs of blocked cells; the same run in the next row makes a taller one
        for j in range(math.ceil((y1 - y0) / step) + 1):
            y, run, now = y0 + j * step, None, set()
            for i in range(math.ceil((x1 - x0) / step) + 1):
                x = x0 + i * step
                bad = x < x1 and y < y1 and hit(p.VECTOR2I(nm(x + step / 2), nm(y + step / 2)))
                if bad and run is None:
                    run = x
                if not bad and run is not None:
                    now.add((run, x))
                    run = None
            done += [(*r, open_.pop(r), y) for r in set(open_) - now]
            for r in now:
                open_.setdefault(r, y)
        L += [f"{word} {a:.3f} {top:.3f} {e:.3f} {low:.3f}" for a, e, top, low in sorted(done)]
    index = {l: i for i, l in enumerate(LAYERS.values())}
    for t in b.GetTracks():
        n = number[t.GetNetname()]
        if t.GetClass() == "PCB_VIA":
            L.append(f"fvia {n} {s(t.GetPosition().x)} {s(t.GetPosition().y)}")
        elif t.GetLayer() in index:
            L.append(f"seg {n} {index[t.GetLayer()]} {s(t.GetWidth())} {s(t.GetStart().x)} {s(t.GetStart().y)} {s(t.GetEnd().x)} {s(t.GetEnd().y)}")
        else:
            raise SystemExit("there is a track on the ground layer")
    for one, two, gap in R["apart"]:                                          # centre to centre, so with a via's radius and half a track
        for here, other in ((one, two), (two, one)):                          # `apart` knows tracks and vias, not pads
            if here in cats:
                for q in (q for _, q in pads if q.GetNetname() and class_of(q.GetNet()) == other):
                    r, e = q.GetBoundingBox(), gap + .35
                    L.append(f"region {cats.index(here)} {-1 if thru(q) else 0} {mm(r.GetLeft()) - e:.3f} {mm(r.GetTop()) - e:.3f} {mm(r.GetRight()) + e:.3f} {mm(r.GetBottom()) + e:.3f} 12")
        g = [[number[n] for n in nets if info[n] and class_of(info[n]) == c] for c in (one, two)]
        if all(g):
            L.append(f"apart {gap + .45:.3f} 25 {len(g[0])} {' '.join(map(str, g[0]))} {len(g[1])} {' '.join(map(str, g[1]))}")
    count, drawn = 0, [t for t in b.GetTracks() if t.GetNetname() == ground]
    joined = lambda one, two: (one.GetLayer() == two.GetLayer() or "PCB_VIA" in (one.GetClass(), two.GetClass())) and any(
        x.HitTest(q) for x, y in ((one, two), (two, one)) for q in (y.GetStart(), y.GetEnd()))
    for name, q in pads:
        if q.GetNetname() != ground or thru(q):
            continue
        # does drawn copper lead from this pad to a via? KiCad's own list of connected items also goes through the poured areas
        todo = [t for t in drawn if (t.GetLayer() == p.F_Cu or t.GetClass() == "PCB_VIA") and (q.HitTest(t.GetStart()) or q.HitTest(t.GetEnd()))]
        seen = {t.m_Uuid.AsString() for t in todo}
        for t in todo:
            for o in drawn:
                if o.m_Uuid.AsString() not in seen and joined(t, o):
                    seen.add(o.m_Uuid.AsString())
                    todo.append(o)
        if not any(t.GetClass() == "PCB_VIA" for t in todo):
            w = info[ground].GetNetClassSlow().GetTrackWidth()
            L.append(f"conn {number[ground]} {name.replace(' ', '_')} PLANE {kind(max(w, ds.m_TrackMinWidth), max(info[ground].GetNetClassSlow().GetClearance(), ds.m_MinClearance))} 1 0")
            count += 1
    if what == "ground":
        L += [f"leave {number[n]}" for n in nets if n != ground]
    Path(out).write_text("\n".join(L) + "\n")
    Path(str(out) + ".names.json").write_text(json.dumps({("STITCH_GND" if n == ground else f"n{i}"): n for n, i in number.items()}))
    print(len(nets), "nets,", len(pads), "pads,", count, "ground vias asked for")


def put(board, routed, out, names):
    b, r, N = load(board), json.loads(Path(routed).read_text()), json.loads(Path(names).read_text())
    at = lambda q: p.VECTOR2I(nm(round(q[0], 4)), nm(round(q[1], 4)))
    done = {(t.GetNetname(), t.GetPosition().x, t.GetPosition().y) for t in b.GetTracks() if t.GetClass() == "PCB_VIA"}

    def via(net, q):
        if (net, at(q).x, at(q).y) in done:
            return
        done.add((net, at(q).x, at(q).y))
        v = p.PCB_VIA(b)
        v.SetPosition(at(q)); v.SetWidth(nm(.6)); v.SetDrill(nm(.3)); v.SetNet(b.FindNet(net))
        b.Add(v)

    for path in r["paths"]:
        net, n, i = N[path["net"]], path["nodes"], 0
        if path["plane"]:
            via(net, path["plane"])
        while i < len(n) - 1:
            if n[i][0] != n[i + 1][0]:
                via(net, n[i][1:]); i += 1
                continue
            d, j = [round(n[i + 1][k] - n[i][k], 3) for k in (1, 2)], i + 1
            while j < len(n) - 1 and n[j + 1][0] == n[i][0] and [round(n[j + 1][k] - n[j][k], 3) for k in (1, 2)] == d:
                j += 1
            t = p.PCB_TRACK(b)
            t.SetStart(at(n[i][1:])); t.SetEnd(at(n[j][1:])); t.SetWidth(nm(path["w"])); t.SetLayer(LAYERS[n[i][0]]); t.SetNet(b.FindNet(net))
            b.Add(t)
            i = j
    for q in r["stitch"]:
        via(N["STITCH_GND"], q)
    save(b, out)


if __name__ == "__main__":
    {"dsn": dsn, "ses": ses, "job": job, "put": put}[sys.argv[1]](*sys.argv[2:])
