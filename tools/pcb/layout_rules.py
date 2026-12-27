"""Measurements for the layout rules in docs/engineering-standards.md that DRC does not make: used by tools.pcb.route_review, no other library needed.

  edge         tracks nearer than 2.3 mm to the board's edge or a cutout, fast ones first. TI wants fast pairs at least 90 mil inside the edge of the ground
               under them (SPRAAR7J p9); the ground ends a little inside the board's edge
  via_in_pad   vias whose hole lies in a solder pad: solder runs down the hole. Right only in a heat pad, or if the via is filled and capped
  heat_pads    large pads of chips, transistors and diodes, with the vias in them or closer than 1 mm: without any, the heat has only its own layer
  stitching    where ground lies on two or more layers: how far it is to the next ground via or pin, and the places beyond 7 mm. 7 mm is a twentieth of a
               wavelength at 1 GHz in FR4, OUR OWN choice; slower boards need less
  test_points  supplies, ground and data lines that no probe reaches (no test point, no pin through the board), and test points on lines that should have none
               (USB, Ethernet, --quiet)
Places to look at, not faults. Not measured: copper under an antenna, the loop of a switching converter, the heat itself (thermal-sim)."""
import math
import re

EDGE, FAR = 2.3, 7.0                                                # mm
DATA = re.compile(r"(.*_)?(SDA|SCL|SCLK|SCK|MISO|MOSI|SDI|SDO|TXD?|RXD?|UART|CAN_?[HL]?|SWDIO|SWCLK|DRDY|INT)(_?\d+)?(_.*)?", re.I)


def measure(p, b, layers, areas, vias, tracks, pads, walk, short, ground, noisy, quiet, pairs):
    """In KiCad's Python. areas: filled pieces with .layer, .net and .has(point); noisy, quiet: does a net's name fit; pairs: nets of USB and Ethernet."""
    mm, name = p.ToMM, b.GetLayerName
    at = lambda q: [round(mm(q.x), 2), round(mm(q.y), 2)]  # noqa: E731
    away = lambda q, r: mm(math.hypot(q.x - r.x, q.y - r.y))  # noqa: E731
    result = {}

    outline = p.SHAPE_POLY_SET()
    if b.GetBoardPolygonOutlines(outline, False) and outline.OutlineCount():
        near = {}                                                   # the lines themselves: the distance to the whole area is 0 everywhere on the board
        borders = [o for i in range(outline.OutlineCount()) for o in [outline.Outline(i), *[outline.Hole(i, k) for k in range(outline.HoleCount(i))]]]
        for t in tracks:
            n = t.GetNetname()
            if ground(n):
                continue
            nodes = walk(t, .5)
            for q in nodes:
                d = mm(math.sqrt(min(o.SquaredDistance(q, True) for o in borders))) - mm(t.GetWidth()) / 2
                if d < EDGE:
                    w = near.setdefault(n, dict(net=n, fast=noisy(n) or n in pairs, nearest_mm=99, mm=0))
                    w["mm"] += mm(t.GetLength()) / len(nodes)
                    if d < w["nearest_mm"]:
                        w.update(nearest_mm=round(d, 2), layer=name(t.GetLayer()), at=at(q))
        result["edge"] = sorted((dict(w, mm=round(w["mm"], 1)) for w in near.values()), key=lambda w: (not w["fast"], w["nearest_mm"]))
    else:
        result["edge"] = None

    by_part = {}
    for r, q in pads:
        by_part.setdefault(r.split(".")[0], []).append(q)
    size = lambda q: mm(q.GetSize().x) * mm(q.GetSize().y)  # noqa: E731

    def heat(r, q):
        if q.GetProperty() == p.PAD_PROP_HEATSINK:
            return True
        many = sorted(size(o) for o in by_part[r.split(".")[0]])
        return bool(re.match(r"(U|Q|D|VR|IC)\d", r)) and len(many) > 2 and size(q) >= max(2, 3 * many[len(many) // 2])
    result["via_in_pad"], result["heat_pads"] = [], []
    for r, q in pads:
        if q.GetAttribute() != p.PAD_ATTRIB_SMD:
            continue
        l = p.F_Cu if q.IsOnLayer(p.F_Cu) else p.B_Cu
        box, hot, count = q.GetBoundingBox(), heat(r, q), 0
        box.Inflate(p.FromMM(1.5))
        shape = q.GetEffectiveShape(l)
        for v in vias:
            c = v.GetPosition()
            if not box.Contains(c) or not v.IsOnLayer(l):
                continue
            hole = p.SHAPE_CIRCLE(c, v.GetDrillValue() // 2)
            count += v.GetNetname() == q.GetNetname() and shape.Collide(hole, p.FromMM(1))
            if shape.Collide(hole, 0):
                result["via_in_pad"].append(dict(pad=r, net=q.GetNetname(), at=at(c), drill_mm=round(mm(v.GetDrillValue()), 2), heat_pad=hot, filled=v.GetFillingMode() == p.FILLING_MODE_FILLED and v.GetCappingMode() == p.CAPPING_MODE_CAPPED))
        if hot:
            result["heat_pads"].append(dict(pad=r, net=q.GetNetname(), mm2=round(size(q), 1), vias=int(count)))
    result["via_in_pad"].sort(key=lambda w: (w["heat_pad"], w["filled"], w["pad"]))
    result["heat_pads"].sort(key=lambda w: w["vias"])

    result["stitching"] = {}
    for net in sorted({a.net for a in areas if ground(a.net)}):
        mine = [a for a in areas if a.net == net]
        if len({a.layer for a in mine}) < 2:
            continue
        ties = [v.GetPosition() for v in vias if v.GetNetname() == net] + [q.GetPosition() for _, q in pads if q.GetNetname() == net and q.GetAttribute() == p.PAD_ATTRIB_PTH]
        boxes, step, places, most = [a.box for a in mine], p.FromMM(2), [], 0
        for x in range(min(k.GetLeft() for k in boxes) + step // 2, max(k.GetRight() for k in boxes), step):
            for y in range(min(k.GetTop() for k in boxes) + step // 2, max(k.GetBottom() for k in boxes), step):
                q = p.VECTOR2I(x, y)
                d = min((away(q, t) for t in ties), default=999)
                if (d > FAR or d > most) and len({a.layer for a in mine if a.has(q)}) > 1:
                    most = max(most, d)
                    places.append((round(d, 1), at(q)))
        far = []
        for d, q in sorted(places, reverse=True):
            if d > FAR and all(math.dist(q, o) > FAR for _, o in far):
                far.append((d, q))
        result["stitching"][net] = dict(vias=len(ties), farthest_mm=round(most, 1), far=far)

    probed = {q.GetNetname() for r, q in pads if r.startswith("TP") or q.GetProperty() == p.PAD_PROP_TESTPOINT or q.GetAttribute() == p.PAD_ATTRIB_PTH}
    supply = {q.GetNetname() for _, q in pads if q.GetPinType().startswith("power") and not re.fullmatch(r"(.*_)?(SW|LX|PHASE|BOOT|BST)(_?\d+)?", short(q.GetNetname()), re.I)} - {""}      # no probe on a switch node
    data = {q.GetNetname() for _, q in pads if noisy(q.GetNetname()) or DATA.fullmatch(short(q.GetNetname()))} - set(pairs) - {""}
    points = {q.GetNetname() for r, q in pads if r.startswith("TP") or q.GetProperty() == p.PAD_PROP_TESTPOINT}
    result["test_points"] = dict(supplies_without=sorted(supply - probed), data_without=sorted(data - supply - probed), wrong=sorted(n for n in points if n in pairs or quiet(n)))
    return result


def show(r, part):
    if r["edge"] is None:
        print("\nDistance to the board's edge: NOT CHECKED, the board has no closed outline")
    else:
        part(f"Tracks closer than {EDGE} mm to the edge, clocks and data (--noisy) first", [f"{w['net']}{' FAST' if w['fast'] else ''}: {w['nearest_mm']} mm on {w['layer']} ({w['at'][0]}, {w['at'][1]}), {w['mm']} mm of it" for w in r["edge"]])
    part("Vias in solder pads", [f"{w['pad']} ({w['net']}) at ({w['at'][0]}, {w['at'][1]}): " + ("heat pad, " if w["heat_pad"] else "") + ("filled and capped" if w["filled"] else "NOT marked as filled and capped") for w in r["via_in_pad"]])
    part("Heat pads, fewest vias first", [f"{w['pad']} ({w['net']}), {w['mm2']} mm2: {w['vias']} vias in it or beside it" for w in r["heat_pads"]])
    part(f"Ground on several layers, places farther than {FAR:g} mm from a ground via", [f"{n} ({w['vias']} vias and pins): {d} mm at ({q[0]}, {q[1]})" for n, w in r["stitching"].items() for d, q in w["far"]])
    t = r["test_points"]
    part("No probe reaches", [f"supply {n}" for n in t["supplies_without"]] + [f"data {n}" for n in t["data_without"]])
    part("Test points where none should be (USB, Ethernet, quiet lines)", t["wrong"])
