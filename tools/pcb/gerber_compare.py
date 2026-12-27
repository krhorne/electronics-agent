"""KiCad's own Python: finished Gerber and drill files against a board, area by area and hole by hole. Nothing to install.

    KICAD_PYTHON tools/pcb/gerber_compare.py GERBER_FOLDER BOARD.kicad_pcb REPORT.json [MASK [PART,PART,...]]

MASK: mm that the solder mask opens round a pad (default: what the board says). PARTS: fitted parts that must have no solder paste (soldered by hand).
The files are read by gerber_read.py, not by KiCad; KiCad gives the board's shapes and joins, subtracts and measures areas. Copper, outline and holes as in
tools.pcb.gerber_check (which needs gerbonara and shapely): the same when no spot thicker than 20 um differs. Besides: solder mask, solder paste and print.
File names end with -F_Cu.gbr, -In1_Cu.gbr, -F_Mask.gbr, -F_Paste.gbr, -F_Silkscreen.gbr, -Edge_Cuts.gbr, -PTH.drl, -NPTH.drl."""
import json
from pathlib import Path
import sys

import pcbnew as p

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gerber_read import holes, read  # noqa: E402

mm2 = lambda s: s.Area() / 1e12  # noqa: E731


def drawn(items):
    total, batch, polarity = p.SHAPE_POLY_SET(), p.SHAPE_POLY_SET(), True
    def close():  # noqa: E306
        nonlocal batch
        batch.Simplify()
        (total.BooleanAdd if polarity else total.BooleanSubtract)(batch)
        batch = p.SHAPE_POLY_SET()
    for dark, rings in items:
        if dark != polarity:
            close()
            polarity = dark
        for ring in rings:
            if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) < 0:      # all rings one way round, or two would cancel
                ring = ring[::-1]
            c = p.SHAPE_LINE_CHAIN()
            for x, y in ring:
                c.Append(int(x), int(y))
            c.SetClosed(True)
            batch.AddOutline(c)
    close()
    return total


def joined(sets):
    out = p.SHAPE_POLY_SET()
    for s in sets:
        out.Append(s)
    out.Simplify()
    return out


def without(a, b):
    out = p.SHAPE_POLY_SET(a)
    out.BooleanSubtract(b)
    return out


def thick(s, half=10000):
    out = p.SHAPE_POLY_SET(s)
    out.Deflate(half, p.CORNER_STRATEGY_ROUND_ALL_CORNERS, 500)
    return out


def places(s):
    s = p.SHAPE_POLY_SET(s)
    return [[round(q.GetCenter().x / 1e6, 2), round(q.GetCenter().y / 1e6, 2)] for i in range(min(s.OutlineCount(), 5)) for q in [s.Outline(i).BBox()]]


def compare(folder, board, margin=None, no_paste=()):
    b = p.LoadBoard(str(board))
    margin = b.GetDesignSettings().m_SolderMaskExpansion / 1e6 if margin is None else margin
    layers = {p.LayerName(n).replace(".", "_"): n for n in b.GetEnabledLayers().CuStack()}
    e = p.SHAPE_POLY_SET()
    b.GetBoardPolygonOutlines(e, False)
    x0, y0 = e.BBox().GetLeft(), e.BBox().GetBottom()
    def home(s):        # to the lower left corner, y upwards  # noqa: E306
        s.Move(p.VECTOR2I(-x0, -y0))
        s.Mirror(p.VECTOR2I(0, 0), p.FLIP_DIRECTION_TOP_BOTTOM)
        return s
    def shape(item, layer, wider=0):  # noqa: E306
        s = p.SHAPE_POLY_SET()
        item.TransformShapeToPolygon(s, layer, int(wider * 1e6), 1000, p.ERROR_INSIDE)
        return s
    find = lambda end: next(Path(folder).glob(f"*{end}"))  # noqa: E731
    pads = [q for f in b.GetFootprints() for q in f.Pads()]
    out, ok = {}, True
    def result(name, a, r):  # noqa: E306
        nonlocal ok
        diff = p.SHAPE_POLY_SET(a)
        diff.BooleanXor(r)
        t = thick(diff)
        out[name] = {"gerber_mm2": round(mm2(a), 2), "board_mm2": round(mm2(r), 2), "difference_mm2": round(mm2(diff), 3), "thicker_than_20um_mm2": round(mm2(t), 6)}
        if t.OutlineCount():
            out[name]["first_places_mm"] = places(t)
            ok = False
    for name, layer in layers.items():
        shapes = []
        for z in b.Zones():
            if not z.GetIsRuleArea() and z.IsOnLayer(layer):
                shapes.append(p.SHAPE_POLY_SET(z.GetFilledPolysList(layer)))
        shapes += [shape(t, layer) for t in b.GetTracks() if t.IsOnLayer(layer) and (t.Type() != p.PCB_VIA_T or t.FlashLayer(layer))]
        shapes += [shape(q, layer) for q in pads if q.IsOnLayer(layer) and q.FlashLayer(layer)]
        result(name, drawn(read(find(f"-{name}.gbr"))), home(joined(shapes)))
    # mask: every pad with its margin (or its own one, as the alignment marks have), nothing else, so that all vias stay covered
    masks = {}
    for name, layer in (("F_Mask", p.F_Mask), ("B_Mask", p.B_Mask)):
        masks[name] = drawn(read(find(f"-{name}.gbr")))
        own = lambda q: q.GetLocalSolderMaskMargin() if q.GetLocalSolderMaskMargin() is not None else q.GetParentFootprint().GetLocalSolderMaskMargin()  # noqa: E731
        result(name, masks[name], home(joined(shape(q, layer, own(q) / 1e6 if own(q) is not None else margin) for q in pads if q.IsOnLayer(layer))))
    # paste: only on pads of fitted surface-mount parts, and on each of them
    paste, need, bare = drawn(read(find("-F_Paste.gbr"))), [], []
    never = {f.GetReference() for f in b.GetFootprints() if not any(q.IsOnLayer(p.F_Paste) for q in f.Pads())}      # test points, for example
    bare_by_design = set()
    for q in pads:
        f = q.GetParentFootprint()
        if q.IsOnLayer(p.F_Cu) and q.GetAttribute() == p.PAD_ATTRIB_SMD and q.GetNumber() and not f.IsDNP() and f.GetReference() not in no_paste:
            if f.GetReference() in never:
                bare_by_design.add(f.GetReference())
                continue
            s = home(shape(q, p.F_Cu))
            need.append(s)
            have = p.SHAPE_POLY_SET(s)
            have.BooleanIntersection(paste)
            if mm2(have) < .45 * mm2(s):
                bare.append(f"{f.GetReference()}-{q.GetNumber()}")
    beside = thick(without(paste, joined(need)))
    out["F_Paste"] = {"paste_mm2": round(mm2(paste), 2), "pads": len(need), "pads_with_less_than_45_percent": sorted(set(bare)), "beside_pads_mm2": round(mm2(beside), 4), **({"smd_parts_without_paste_on_the_board": sorted(bare_by_design)} if bare_by_design else {})}
    ok &= not beside.OutlineCount() and not bare
    # print: nothing on an open pad, nothing outside the board
    ink = drawn(read(find("-F_Silkscreen.gbr")))
    on_pad = p.SHAPE_POLY_SET(ink)
    on_pad.BooleanIntersection(masks["F_Mask"])
    outside = thick(without(ink, home(p.SHAPE_POLY_SET(e))))
    out["F_Silkscreen"] = {"ink_mm2": round(mm2(ink), 2), "on_open_pads_mm2": round(mm2(on_pad), 4), "outside_the_board_mm2": round(mm2(outside), 4)}
    ok &= not thick(on_pad).OutlineCount() and not outside.OutlineCount()
    edge = drawn(read(find("-Edge_Cuts.gbr"))).BBox()
    line = (edge.GetWidth() - e.BBox().GetWidth()) / 2
    out["outline_mm"] = [round((v - 2 * line) / 1e6, 3) for v in (edge.GetWidth(), edge.GetHeight())]
    out["outline_origin_mm"] = [round((v + line) / 1e6, 3) for v in (edge.GetLeft(), edge.GetTop())]
    ok &= out["outline_mm"] == [round(v / 1e6, 3) for v in (e.BBox().GetWidth(), e.BBox().GetHeight())] and max(map(abs, out["outline_origin_mm"])) < .002
    want = {"PTH": [], "NPTH": []}
    for t in b.GetTracks():
        if t.Type() == p.PCB_VIA_T:
            want["PTH"].append((t.GetPosition(), t.GetDrillValue()))
    for q in pads:
        if q.GetDrillSize().x:
            want["NPTH" if q.GetAttribute() == p.PAD_ATTRIB_NPTH else "PTH"].append((q.GetPosition(), q.GetDrillSize().x))
    for kind, w in want.items():
        have, w = sorted(holes(find(f"-{kind}.drl"))), [(round((c.x - x0) / 1e6, 4), round((y0 - c.y) / 1e6, 4), d / 1e6) for c, d in w]
        left = list(w)
        for h in have:
            near = min(left, key=lambda q: max(abs(q[0] - h[0]), abs(q[1] - h[1]), abs(q[2] - h[2])), default=None)
            if near and max(abs(near[i] - h[i]) for i in range(3)) < .002:
                left.remove(near)
        same = not left and len(have) == len(w)
        out[kind] = {"holes": len(have), "on_board": len(w), "same": same}
        ok &= same
    out["passed"] = bool(ok)
    return out


if __name__ == "__main__":
    r = compare(sys.argv[1], sys.argv[2], *map(float, sys.argv[4:5]), no_paste=sys.argv[5].split(",") if len(sys.argv) > 5 else ())
    Path(sys.argv[3]).write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(r, indent=1))
