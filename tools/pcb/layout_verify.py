"""Independent checks of a placed multilayer board, from the saved file only (no pcbnew, no worker code).

Checks the copper stack, absence of tracks/vias, every schematic footprint's identity, placement and pad nets
against the exported netlist, board-only mounting holes, the declared zones and rule areas, and the isolation
barrier: primary-net copper stays left of the barrier band, island copper right of it, and the minimum copper
distance between the two domains is reported (pads of a declared barrier part's own package are exempt and
reported separately).
"""
import math
from pathlib import Path

from tools.schematic.sexpr import parse, child, children
from .verify import xml_endpoints


def transform(fp_at, pad_at):
    """Pad centre in board coordinates. KiCad rotates footprint-local (x, y) by R as (x cos R + y sin R,
    -x sin R + y cos R) in its y-down frame (probed: R = 90 maps (x, y) to (y, -x))."""
    x0, y0, rot = fp_at
    x, y = pad_at
    r = math.radians(rot)
    return (x0 + x * math.cos(r) + y * math.sin(r), y0 - x * math.sin(r) + y * math.cos(r))


def pad_box(centre, size, angle):
    """Axis-aligned copper box of a pad whose absolute angle is a multiple of 90 degrees; otherwise the
    enclosing circle's box (conservative)."""
    w, h = size
    a = angle % 180
    if abs(a) < 1e-6:
        hw, hh = w / 2, h / 2
    elif abs(a - 90) < 1e-6:
        hw, hh = h / 2, w / 2
    else:
        hw = hh = math.hypot(w, h) / 2
    return (centre[0] - hw, centre[1] - hh, centre[0] + hw, centre[1] + hh)


def box_distance(a, b):
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return math.hypot(dx, dy)


def _at(item):
    vals = [float(v) for v in child(item, "at")[1:]]
    return vals + [0.0] * (3 - len(vals))


def barrier_pairs(prim, isl, exempt, exceptions=()):
    """Closest primary-island pair. Pads of one exempt barrier package are measured separately (package-internal).
    exceptions (opt-in, layout spec domains.barrier_pad_exceptions):
    [{"pad": "REF.PIN", "min_mm": x, "nets": [...], "reason": ...}]: pairs of that pad with copper on one of the listed
    nets (other than the pad's own package, which `exempt` covers) are held to min_mm instead of the general
    separation and reported separately. Every other pair with that pad keeps the general separation.
    Returns best, best_pair, package_internal, exception_minima, problems."""
    limits = {e["pad"]: (float(e["min_mm"]), set(e["nets"])) for e in exceptions}
    best, best_pair, pkg, exc, problems = math.inf, None, {}, {}, []
    for a in prim:
        for b in isl:
            d = box_distance(a["box"], b["box"])
            if a["ref"] == b["ref"] and a["ref"] in exempt:
                pkg[a["ref"]] = min(pkg.get(a["ref"], math.inf), d)
                continue
            keys = [k for k, other in ((f"{a['ref']}.{a['pad']}", b), (f"{b['ref']}.{b['pad']}", a))
                    if k in limits and other["net"] in limits[k][1] and other["ref"] != k.split(".")[0]]
            if keys:
                for k in keys:
                    exc[k] = min(exc.get(k, math.inf), d)
                    if d < limits[k][0]:
                        problems.append(f"{k}: barrier-exception copper separation {d:.3f} mm < {limits[k][0]}")
                continue
            if d < best:
                best, best_pair = d, (f"{a['ref']}.{a['pad']}", f"{b['ref']}.{b['pad']}")
    return best, best_pair, pkg, exc, sorted(set(problems))


def native_disagreement(rows, native):
    """Largest distance between an independently computed pad centre and the native one. Pads that share a number (a heat
    tab and its pin) are matched one to one, nearest first. Infinite when the two files disagree on how many there are."""
    groups = {}
    for row in rows:
        if row["centre"] is not None:
            groups.setdefault((row["ref"], row["pad"]), []).append(row["centre"])
    worst = 0.0
    for (ref, number), centres in groups.items():
        left = [n["at"] for n in native["footprints"].get(ref, {"pads": []})["pads"] if n["number"] == number]
        if len(left) != len(centres):
            return math.inf
        pairs = sorted((math.dist(a, c), i, k) for i, a in enumerate(centres) for k, c in enumerate(left))
        done, used = set(), set()
        for d, i, k in pairs:
            if i not in done and k not in used:
                done.add(i)
                used.add(k)
                worst = max(worst, d)
    return worst


def pad_layers(tokens):
    """Copper layers of a pad's (layers ...) list: None for all of them."""
    on = {str(v) for v in tokens}
    if "*.Cu" in on:
        return None
    return {q for v in on for q in (("F.Cu", "B.Cu") if v == "F&B.Cu" else (v,))}


def _inside(p, points):
    hit = False
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < (x1 - x0) * (p[1] - y0) / (y1 - y0) + x0:
            hit = not hit
    return hit


def _point_segment(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0.0 if n == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _segments(a, b, c, d):
    side = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])  # noqa: E731
    if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
        return 0.0
    return min(_point_segment(a, c, d), _point_segment(b, c, d), _point_segment(c, a, b), _point_segment(d, a, b))


def fill_barrier(fills, copper, primary, reach=12.0):
    """Closest primary-island pair that includes a zone fill, on the same layer. fills: [{net, layer, points}];
    copper: [{ref, pad, net, box, layers, round}] with layers a set or None for every layer. reach: fill edges further than this
    from the other domain's copper are skipped, so a result above it only means 'more than reach'."""
    edges = [(f, a, b) for f in fills for a, b in zip(f["points"], f["points"][1:] + f["points"][:1])]
    domain = lambda net: net in primary  # noqa: E731
    best, pair = math.inf, None
    hull = lambda boxes: (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))  # noqa: E731
    outline = [hull([(x, y, x, y) for x, y in f["points"]]) for f in fills]
    # Copper that lies wholly inside a fill of the other domain touches none of its edges.
    for f, around in zip(fills, outline):
        for c in copper:
            x0, y0, x1, y1 = c["box"]
            if c["net"] and domain(c["net"]) != domain(f["net"]) and (c["layers"] is None or f["layer"] in c["layers"]) \
                    and box_distance(around, c["box"]) == 0 and _inside(((x0 + x1) / 2, (y0 + y1) / 2), f["points"]):
                return 0.0, (f"{c['ref']}.{c['pad']}", f"{f['net']} fill {f['layer']}")
        for g in fills:
            if domain(g["net"]) != domain(f["net"]) and g["layer"] == f["layer"] and _inside(g["points"][0], f["points"]):
                return 0.0, (f"fill.{g['layer']}", f"{f['net']} fill {f['layer']}")
    rows = [(c, [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))])
            for c in copper if c["net"] for x0, y0, x1, y1 in [c["box"]]]
    rows += [(dict(ref="fill", pad=f["layer"], net=f["net"], layers={f["layer"]}, box=(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))),
              [(a, b)]) for f, a, b in edges if domain(f["net"])]
    # Only edges near the other domain matter. Nearest first: the smaller `best` is, the more of the rest falls away. No result changes by this.
    near = {d: hull([c["box"] for c, _ in rows if domain(c["net"]) != d]) for d in {domain(f["net"]) for f in fills} if any(domain(c["net"]) != d for c, _ in rows)}
    order = []
    for f, a, b in edges:
        box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        if domain(f["net"]) in near:
            order.append((box_distance(box, near[domain(f["net"])]), len(order), f, a, b, box))
    far = {d: hull([q[5] for q in order if domain(q[2]["net"]) == d]) for d in near if any(domain(q[2]["net"]) == d for q in order)}
    rows = {d: [(c, sides) for c, sides in rows if domain(c["net"]) != d and box_distance(c["box"], far[d]) < reach] for d in far}
    for away, _, f, a, b, box in sorted(order, key=lambda q: q[:2]):
        if away >= min(best, reach):
            break
        for c, sides in rows[domain(f["net"])]:
            if domain(c["net"]) == domain(f["net"]) or (c["layers"] is not None and f["layer"] not in c["layers"]):
                continue
            if box_distance(box, c["box"]) >= min(best, reach):
                continue
            if c.get("round"):  # circular pad or via: its true shape, not its box
                x0, y0, x1, y1 = c["box"]
                d = max(0.0, _point_segment(((x0 + x1) / 2, (y0 + y1) / 2), a, b) - (x1 - x0) / 2)
            else:
                d = min(_segments(a, b, u, v) for u, v in sides)
            if d < best:
                best, pair = d, (f"{c['ref']}.{c['pad']}", f"{f['net']} fill {f['layer']}")
    return best, pair


def unfilled_zones(wanted, fills):
    """Names of the wanted zones without a fill of their own. A fill counts only for the zone it was saved in: another zone may
    have the same net and layer."""
    have = {(f["zone"], f["net"], f["layer"]) for f in fills}
    return [z["name"] for z in wanted if (z["name"], z["net"], z["layer"]) not in have]


def off_side(box, is_primary, band, end=None, tolerance=0.0):
    """Is copper (x0, y0, x1, y1) in or beyond the barrier band? Primary copper belongs left of it, all other copper right.
    end (opt-in, layout spec domains.barrier_end_y = [y0, y1]): the primary area stops at y0, and island copper may use the full width below y1.
    The box of a shape that goes round the corner reaches into the band although the shape does not: pass its parts (fills: see below)."""
    x0, y0, x1, y1 = box
    if is_primary:
        return x1 > band[0] + tolerance or (end is not None and y1 > end[0] + tolerance)
    return x0 < band[1] - tolerance and (end is None or y0 < end[1] - tolerance)


def _enters_corner(a, b, x, y):
    """Has the line from a to b a point left of x and above y? Exact, also for a slanted line, whose box may reach there although the line does not."""
    lo, hi = 0.0, 1.0
    for start, end, limit in ((a[0], b[0], x), (a[1], b[1], y)):
        if start >= limit and end >= limit:
            return False
        if start >= limit:
            lo = max(lo, (start - limit) / (start - end))
        elif end >= limit:
            hi = min(hi, (limit - start) / (end - start))
    return lo < hi


def fills_off_side(fills, primary, band, tolerance=1e-3, end=None):
    """Fills that reach into the barrier band (left edge, right edge): primary copper belongs left of it, all other copper right."""
    def bad(f):
        q = f["points"]
        if end is None or f["net"] in primary:
            return off_side((min(p[0] for p in q), min(p[1] for p in q), max(p[0] for p in q), max(p[1] for p in q)), f["net"] in primary, band, end, tolerance)
        # Edge by edge, and the area's own corner: a fill round the corner has no edge inside the band, a fill across it has one or covers the corner.
        edges = zip(q, q[1:] + q[:1])
        return any(_enters_corner(a, b, band[1] - tolerance, end[1] - tolerance) for a, b in edges) \
            or point_inside((band[1] - 2 * tolerance, end[1] - 2 * tolerance), q)
    return [f for f in fills if bad(f)]


def arc_box(start, mid, end):
    """Box of an arc's middle line through three points, with its bulge: an arc can reach further than all three."""
    points = [start, mid, end]
    (ax, ay), (bx, by), (cx, cy) = points
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) > 1e-9:                             # not a straight line
        a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
        ux, uy = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d, (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
        turn = lambda p: (math.atan2(p[1] - uy, p[0] - ux) - math.atan2(ay - uy, ax - ux)) % (2 * math.pi)  # noqa: E731
        rad, over, reach = math.hypot(ax - ux, ay - uy), turn(mid), turn(end)
        for q in ((ux + rad, uy), (ux - rad, uy), (ux, uy + rad), (ux, uy - rad)):       # the circle's four outermost points, if the arc passes them
            if (turn(q) <= reach) == (over <= reach):
                points.append(q)
    return (min(q[0] for q in points), min(q[1] for q in points), max(q[0] for q in points), max(q[1] for q in points))


def join(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def shape_box(item, at=(0.0, 0.0, 0.0)):
    """Box of a drawn line, rectangle, polygon, circle, arc or text, with its line width, in board coordinates. Text: a square around its place, as wide as the whole text could be."""
    first = lambda q, tag: next(iter(children(q, tag)), None)  # noqa: E731
    place = lambda q: transform(at, [float(q[1]), float(q[2])])  # noqa: E731
    one = lambda tag: place(child(item, tag))  # noqa: E731
    kind = str(item[0])
    grow = float((first(first(item, "stroke") or item, "width") or [0, 0])[1]) / 2
    boxes = [(*q, *q) for q in [place(q) for tag in ("start", "end", "center", "at") for q in children(item, tag)]]
    for pts in children(item, "pts"):
        boxes += [(*q, *q) for q in [place(q) for q in pts[1:] if q[0] == "xy"]]
        boxes += [arc_box(*[place(child(q, tag)) for tag in ("start", "mid", "end")]) for q in pts[1:] if q[0] == "arc"]
    if kind.endswith("rect"):                     # turned with its part: all four corners
        (x0, y0), (x1, y1) = [[float(v) for v in child(item, tag)[1:3]] for tag in ("start", "end")]
        boxes += [(*q, *q) for q in [transform(at, c) for c in ((x0, y1), (x1, y0))]]
    if kind.endswith("arc"):
        boxes.append(arc_box(one("start"), one("mid"), one("end")))
    if kind.endswith("circle"):
        grow += math.dist(one("center"), one("end"))
    if kind.endswith("text") or kind == "property":
        font = first(first(item, "effects") or item, "font")
        size = max([float(v) for v in (first(font or item, "size") or [0, 1, 1])[1:3]])
        grow = 2.0 * max(1.0, size) * max(1, *(len(str(v)) for v in item[1:] if not isinstance(v, list)))          # the text is one of the plain words: (fp_text user "text" ...)
    x0, y0, x1, y1 = join(boxes)
    return (x0 - grow, y0 - grow, x1 + grow, y1 + grow)


def pad_copper(pad, at):
    """Box of a pad's copper: its shape may stand beside its place (offset), and a custom shape has drawn parts."""
    place = _at(pad)
    turned = (*transform(at, place[:2]), place[2])
    w, h = [float(v) for v in child(pad, "size")[1:3]]
    grow = [abs(float(v)) for q in children(pad, "rect_delta") for v in q[1:3]] or [0.0, 0.0]              # a trapezoid: one side is longer than the size says
    offset = [[float(v) for v in q[1:3]] for d in children(pad, "drill") for q in children(d, "offset")] or [[0.0, 0.0]]
    boxes = [pad_box(transform(turned, offset[0]), (w + max(grow), h + max(grow)), place[2])]
    boxes += [shape_box(q, (*transform(turned, offset[0]), place[2])) for prim in children(pad, "primitives") for q in prim[1:] if isinstance(q, list) and str(q[0]).startswith("gr_") and str(q[0]) != "gr_bbox"]
    return join(boxes)


DRAWN = tuple(f"{who}_{what}" for who in ("gr", "fp") for what in ("line", "rect", "circle", "arc", "poly", "curve", "text", "text_box")) + ("property",)
ELSEWHERE = {"segment", "arc", "via", "zone", "pad", "footprint", "generated"}          # checked by themselves; a generated pattern lists tracks that stand in the file too


def drawn_copper(node, at=(0.0, 0.0, 0.0)):
    """What is drawn on a copper layer, as [{ref, pad, net, box, layers}]. node: the board or a footprint, at: the footprint's place.
    box is None for a kind whose size is not known here (dimension, table, bar code, target, picture): that is a problem by itself."""
    out = []
    first = lambda q, tag: next(iter(children(q, tag)), None)  # noqa: E731
    for item in (q for q in node if isinstance(q, list) and q and str(q[0]) not in ELSEWHERE):
        on = {str(v) for v in [w for tag in ("layer", "layers") for q in children(item, tag) for w in q[1:]] if str(v).endswith(".Cu") and not isinstance(v, list)}
        if not on or (str(item[0]) == "property" and str((first(item, "hide") or [0, "no"])[1]) == "yes"):
            continue
        out.append({"ref": str(item[0]), "pad": "", "net": (first(item, "net") or [None, None])[-1], "layers": None if "*.Cu" in on else on, "box": shape_box(item, at) if str(item[0]) in DRAWN else None})
    return out


def in_gap(rows, band, end=None):
    """Copper without a net that lies in the isolation gap or reaches into it. It belongs to neither side, so the distances between the two sides
    do not show it, but it shortens the way across."""
    return [r for r in rows if not r["net"] and off_side(r["box"], True, band, end) and off_side(r["box"], False, band, end)]


def point_inside(p, polygon):
    inside = False
    for (xa, ya), (xb, yb) in zip(polygon, polygon[1:] + polygon[:1]):
        if (ya > p[1]) != (yb > p[1]) and p[0] < (xb - xa) * (p[1] - ya) / (yb - ya) + xa:
            inside = not inside
    return inside


def verify_layout(board_path, netlist_path, spec, native=None, routed=False):
    tree = parse(Path(board_path).read_text(encoding="utf-8-sig"))
    if tree[0] != "kicad_pcb":
        raise ValueError("Not a native PCB")
    if not routed and any(children(tree, tag) for tag in ("segment", "via", "arc")):
        raise ValueError("Unexpected copper routing in an unrouted layout")
    copper = [l[1] for l in child(tree, "layers")[1:] if isinstance(l, list) and str(l[1]).endswith(".Cu")]
    if copper != ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"] and sorted(copper) != sorted(["F.Cu", "In1.Cu", "In2.Cu",
                                                                                       "B.Cu"]):
        raise ValueError(f"Expected four copper layers, found {copper}")
    sch, expected = xml_endpoints(netlist_path)
    holes = {h["ref"]: h for h in spec["mounting_holes"]}
    primary = set(spec["domains"]["primary_nets"])
    band, band_end = spec["domains"]["barrier_x"], spec["domains"].get("barrier_end_y")
    exempt = set(spec["domains"]["barrier_package_exempt"])
    actual, identities, pads_all, problems = {}, {}, [], []
    loose = drawn_copper(tree)                    # copper that is no pad, track, via or zone
    for fp in children(tree, "footprint"):
        props = {q[1]: q[2] for q in children(fp, "property")}
        ref = props.get("Reference")
        at = _at(fp)
        loose += drawn_copper(fp, at)
        if any(children(pad, "padstack") for pad in children(fp, "pad")):
            problems.append(f"{ref}: a pad with its own shape on each layer is not checked, so it must not be there")
        for pad in children(fp, "pad"):           # pads without a number or on a board-only part; a plain hole has no copper
            size, drill, on = [float(v) for v in child(pad, "size")[1:3]], next(iter(children(pad, "drill")), None), pad_layers(child(pad, "layers")[1:])
            bare = pad[2] == "np_thru_hole" and drill and drill[1] != "oval" and max(size) <= float(drill[1]) + 1e-6
            if (not pad[1] or ref in holes) and not bare and (on is None or any(v.endswith(".Cu") for v in on)):
                loose.append({"ref": ref, "pad": pad[1], "net": next((q[-1] for q in children(pad, "net")), None), "layers": on, "box": pad_copper(pad, at)})
        if ref in holes:
            attrs = child(fp, "attr") or []
            if "board_only" not in attrs:
                problems.append(f"{ref}: mounting hole not board-only")
            if any(abs(a - b) > 1e-6 for a, b in zip(at, [*holes[ref]["at"], 0])):
                problems.append(f"{ref}: mounting hole position")
            identities[ref] = {"mounting_hole": True}
            continue
        if ref not in sch or ref in identities:
            raise ValueError(f"Unexpected/duplicate PCB reference {ref}")
        if props.get("Value") != sch[ref]["value"] or fp[1] != sch[ref]["footprint"]:
            raise ValueError(f"Footprint/value mismatch: {ref}")
        if child(fp, "path")[1] != sch[ref]["path"]:
            raise ValueError(f"Schematic UUID association mismatch: {ref}")
        want = spec["placements"][ref]
        # KiCad saves angles in (-180, 180]; compare rotation modulo 360 (e.g. -90 == 270).
        if abs(at[0] - want[0]) > 1e-6 or abs(at[1] - want[1]) > 1e-6 or \
                abs(((at[2] - want[2]) + 180) % 360 - 180) > 1e-6:
            raise ValueError(f"Saved placement mismatch: {ref}")
        identities[ref] = {"path": child(fp, "path")[1], "footprint": fp[1], "value": props["Value"]}
        for pad in children(fp, "pad"):
            if not pad[1]:
                continue  # unnumbered paste/aperture pad: no electrical pin
            net = child(pad, "net")
            name = None if net is None else (net[2] if len(net) > 2 else net[1])
            name = name and name.replace("{slash}", "/")  # KiCad escapes a '/' inside an unconnected pin's net name
            actual[(ref, pad[1])] = name
            local = _at(pad)
            centre = transform(at, local[:2])
            box = pad_copper(pad, at)
            pads_all.append({"ref": ref, "pad": pad[1], "net": name, "box": box, "centre": centre, "layers": pad_layers(child(pad, "layers")[1:]),
                             "round": pad[3] == "circle"})
    missing = set(sch) - set(identities)
    if missing:
        raise ValueError(f"Missing footprints: {sorted(missing)}")
    expected_named = {k: v for k, v in expected.items()}
    if {k: v for k, v in actual.items()} != expected_named:
        diff = sorted(k for k in set(actual) | set(expected_named) if actual.get(k) != expected_named.get(k))
        raise ValueError(f"PCB pad nets differ from the schematic netlist: {diff[:10]}")
    if set(holes) - set(identities):
        problems.append("missing mounting holes")
    # Native/independent agreement on pad centres validates the transform convention.
    if native:
        worst = native_disagreement(pads_all, native)
        if worst > 1e-3:
            problems.append(f"independent pad transform disagrees with native positions by {worst:.4f} mm")
    # Routed copper (tracks, arcs, vias) joins the barrier check as conservative axis-aligned boxes.
    for kind in ("segment", "arc", "via"):
        for item in children(tree, kind):
            net = next((q[1] for q in children(item, "net")), None)
            if children(item, "padstack"):
                problems.append(f"{kind} with its own size on each layer is not checked, so it must not be there")
            if kind == "via":
                c = [float(v) for v in child(item, "at")[1:3]]
                r = float(child(item, "size")[1]) / 2
                box = (c[0] - r, c[1] - r, c[0] + r, c[1] + r)
            else:
                pts = [[float(v) for v in child(item, k)[1:3]] for k in (("start", "mid", "end") if kind == "arc" else ("start", "end"))]
                x0, y0, x1, y1 = arc_box(*pts) if kind == "arc" else join([(*q, *q) for q in pts])
                hw = float(child(item, "width")[1]) / 2
                box = (x0 - hw, y0 - hw, x1 + hw, y1 + hw)
            pads_all.append({"ref": kind, "pad": "", "net": net, "box": box, "centre": None,
                             "layers": None if kind == "via" else {str(child(item, "layer")[1])}, "round": kind == "via"})
    # Drawn copper and pads without a number: with a net it is held to the same rules as a track, without one it must stay out of the gap (in_gap).
    problems += [f"{r['ref']} on a copper layer: its size is not checked, so it must not be there" for r in loose if r["box"] is None]
    pads_all += [{**r, "centre": None, "round": False} for r in loose if r["box"]]
    # Isolation barrier.
    prim = [r for r in pads_all if r["net"] in primary]
    isl = [r for r in pads_all if r["net"] and r["net"] not in primary]
    for r in prim:
        if off_side(r["box"], True, band, band_end) and r["ref"] not in exempt:
            problems.append(f"primary copper {r['ref']}.{r['pad']} ({r['net']}) is not on its side of the barrier band")
    for r in isl:
        if off_side(r["box"], False, band, band_end) and r["ref"] not in exempt:
            problems.append(f"island copper {r['ref']}.{r['pad']} ({r['net']}) is not on its side of the barrier band")
    best, best_pair, pkg, exc, exc_problems = barrier_pairs(
        prim, isl, exempt, spec["domains"].get("barrier_pad_exceptions", []))
    problems += exc_problems
    if best < spec["domains"]["min_separation_mm"]:
        problems.append(f"primary-island copper separation {best:.3f} mm < {spec['domains']['min_separation_mm']}")
    zones, fills = [], []

    def opt(node, tag):
        found = [s for s in node if isinstance(s, list) and s and s[0] == tag]
        return found[0] if found else None

    for z in children(tree, "zone"):
        name, keep, net = opt(z, "name"), opt(z, "keepout"), opt(z, "net") or opt(z, "net_name")
        layers = (opt(z, "layers") or opt(z, "layer") or [None])[1:]
        flags = {s[0]: s[1] for s in (keep or [])[1:] if isinstance(s, list)}
        zones.append({"name": name[1] if name else None, "rule_area": keep is not None,
                      "net": net[1] if net else None, "layers": layers, "keepout": flags})
        for f in (q for q in z if isinstance(q, list) and q and q[0] == "filled_polygon"):
            fills.append({"zone": name[1] if name else None, "net": net[1] if net else None, "layer": str(child(f, "layer")[1]), "points": [(float(q[1]), float(q[2])) for q in child(f, "pts")[1:] if q[0] == "xy"]})
    for r in in_gap(pads_all + [{"ref": "fill", "pad": f["layer"], "net": f["net"], "box": (min(p[0] for p in f["points"]), min(p[1] for p in f["points"]), max(p[0] for p in f["points"]), max(p[1] for p in f["points"]))}
                                        for f in fills], band, band_end):
        problems.append(f"copper without a net in the isolation gap: {r['ref']}.{r['pad']} at {r['box'][0]:.2f}, {r['box'][1]:.2f}")
    # Zone fills: present on a routed board, on their side of the band, and clear of the other domain on the same layer.
    if routed:
        problems += [f"zone without a fill: {name}" for name in unfilled_zones(spec["zones"], fills)]
    problems += [f"{f['net']} fill on {f['layer']} is not on its side of the barrier band" for f in fills_off_side(fills, primary, band, end=band_end)]
    fill_best, fill_pair = fill_barrier(fills, pads_all, primary)
    if fill_best < spec["domains"]["min_separation_mm"]:
        problems.append(f"zone fill across the barrier: {fill_best:.3f} mm < {spec['domains']['min_separation_mm']} ({fill_pair})")
    for z in spec["zones"]:
        if not any(r["name"] == z["name"] and not r["rule_area"] and r["net"] == z["net"] and r["layers"] ==
                   [z["layer"]] for r in zones):
            problems.append(f"zone missing or wrong: {z['name']}")
    for k in spec["keepouts"]:
        want_flags = {"tracks": "allowed" if k.get("tracks") else "not_allowed", "vias": "not_allowed", "copperpour": "not_allowed"}
        rows = [r for r in zones if r["name"] == k["name"] and r["rule_area"]]
        if not rows or sorted(rows[0]["layers"]) != sorted(copper) or any(
                rows[0]["keepout"].get(f) != v for f, v in want_flags.items()):
            problems.append(f"keepout missing or not on every copper layer: {k['name']}")
    return {"passed": not problems, "problems": problems, "component_count": len(identities) - len(holes),
            "mounting_holes": sorted(set(holes) & set(identities)), "pad_endpoints": len(actual),
            "copper_layers": copper, "min_primary_island_copper_mm": round(best, 3),
            "closest_pair": best_pair, "min_fill_to_other_domain_mm": round(fill_best, 3) if math.isfinite(fill_best) else None, "closest_fill_pair": fill_pair, "barrier_package_internal_mm": {k: round(v, 3) for k, v in pkg.items()},
            "barrier_pad_exceptions_mm": {k: round(v, 3) for k, v in exc.items()},
            "zones": zones, "unrouted": not routed}
