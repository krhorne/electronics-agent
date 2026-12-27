"""Facts for the review of a routed board that ERC and DRC do not give: return paths, layer changes, pairs, supplies, single vias.

    python -m tools.pcb.route_review <board.kicad_pcb> [--ground REGEX] [--quiet REGEX] [--noisy REGEX] [--currents FILE] [--json FILE]
                                       [--usb REGEX] [--ethernet REGEX] [--gigabit]

  --ground   the ground nets, default "(.*[_/])?A?D?GND.*" (matched against the name without the sheet path, like all patterns here)
  --quiet    measuring and reference lines; with --noisy: how close the clock, data and switching lines come to them
  --noisy    clock, data and switching nets
  --currents A at the pins of the nets that carry much: are traces, vias and areas wide enough? See tools.pcb.currents; that part needs numpy
  --usb, --ethernet   data lines (both of each pair) if their names do not say so; takes the place of the built-in names of that kind. The two
             names of a pair must still differ only in P/N, P/M or +/-
  --gigabit  the Ethernet pairs run at 1 Gbit instead of 100 Mbit: half the length difference
The rest uses only KiCad's own Python, needs no other library, runs on Windows and macOS, and changes nothing in the board. Tracks, pads and the SAVED
zone fills count as copper: fill the zones first. It lists places to look at; which of them matter, the engineer decides
(.claude/skills/pcb-review). It knows nothing about edges or the circuit, and about currents only what --currents says.

What is listed
  nets        length, layers, narrowest track, vias, and the resistance of all its tracks in a row (too high where a net branches)
  no_return   stretches of a track without a filled area on the next copper layer: the return current has to go around. Names the track
              that lies there instead, if there is one
  other_plane stretches whose next copper layer is filled, but not with ground (a supply area): fine only with capacitors to ground near by
  layer_change vias of nets that are neither ground nor supply (a net with a capacitor to ground counts as a supply), 
              with the distance to the next ground via: the return current changes the layer there
  fast_pairs  USB and Ethernet pairs against their limits: length, impedance, vias, stubs, ground under them, running apart, other lines beside
              them. These ARE faults until someone shows why not. Limits, sources and names: tools.pcb.pairs
  half_pairs  names like one line of a data pair, but no net has the other name: such a pair is not checked by anybody. KiCad's own rules
              see even fewer names (docs/engineering-standards.md)
  pairs       nets whose names differ only in P/N, P/M or +/-: difference of the lengths, vias
  edge, via_in_pad, heat_pads, stitching, test_points   for the layout rules in docs/engineering-standards.md: see tools.pcb.layout_rules
  quiet       shortest distance to a noisy line, on the same layer and on any layer seen from above, and the length run closer than 1 mm
  supply_pins each supply pin of an integrated circuit: nearest capacitor on the same net, copper to copper
  single_vias what is cut off if one via is open: supplies first, then ground, then signals. tools.pcb.single_vias gives the same list, but
              needs shapely
  open        nets that are not in one piece"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

GROUND = r"(.*[_/])?[AD]?GND.*"


def worker(pcb, opt, out):
    """Runs in KiCad's Python."""
    import math
    import layout_rules                                             # both beside this file; tools.pcb is not in KiCad's Python
    import pairs as fast
    import pcbnew as p
    b = p.LoadBoard(pcb)
    mm, short = p.ToMM, lambda n: n.rsplit("/", 1)[-1]
    layers = list(b.GetEnabledLayers().CuStack())
    name = b.GetLayerName
    fits = lambda pattern, net: bool(pattern) and bool(re.fullmatch(pattern, short(net)))  # noqa: E731
    ground = lambda net: fits(opt["ground"], net)  # noqa: E731
    at = lambda v: [round(mm(v.x), 2), round(mm(v.y), 2)]  # noqa: E731
    vias = [t for t in b.GetTracks() if t.GetClass() == "PCB_VIA"]
    tracks = [t for t in b.GetTracks() if t.GetClass() != "PCB_VIA"]
    pads = [(f.GetReference() + "." + q.GetNumber(), q) for f in b.GetFootprints() for q in f.Pads() if q.GetNumber()]
    fills = []                                                      # (layer, net, one connected piece)
    for z in b.Zones():
        if z.GetIsRuleArea():
            continue
        for l in layers:
            if z.IsOnLayer(l):
                s = z.GetFilledPolysList(l)
                for i in range(s.OutlineCount()):
                    piece = p.SHAPE_POLY_SET(s.Outline(i))
                    for h in range(s.HoleCount(i)):
                        piece.AddHole(s.Hole(i, h))
                    fills.append((l, z.GetNetname(), piece))
    if any(not z.GetIsRuleArea() for z in b.Zones()) and not fills:
        raise SystemExit("The zones of this board are not filled: fill them in KiCad and save first")
    copper = {b.GetLayerID(l): um for l, um in opt["copper"].items()}      # thickness by layer, um
    result = dict(board=str(pcb), layers=[name(l) for l in layers], copper_um={name(l): round(copper.get(l, 35), 1) for l in layers}, stackup_in_file=bool(copper))

    # nets
    nets, by_net = {}, {}
    for t in tracks:
        by_net.setdefault(t.GetNetname(), []).append(t)
    for net, ts in by_net.items():
        n = nets[net] = dict(mm=0, layers=[], narrowest_mm=9e9, vias=0, milliohm=0)
        for t in ts:
            length, width = mm(t.GetLength()), mm(t.GetWidth())
            n["mm"] += length
            n["narrowest_mm"] = min(n["narrowest_mm"], width)
            n["milliohm"] += length / width * 1.72e-8 / (copper.get(t.GetLayer(), 35) * 1e-6) * 1e3
            if name(t.GetLayer()) not in n["layers"]:
                n["layers"].append(name(t.GetLayer()))
        n.update(mm=round(n["mm"], 2), milliohm=round(n["milliohm"], 1), narrowest_mm=round(n["narrowest_mm"], 3))
    for v in vias:
        if v.GetNetname() in nets:
            nets[v.GetNetname()]["vias"] += 1
    result["nets"] = nets

    # return paths: walk along every track, look at the copper on the next layers
    class Fill:
        def __init__(self, layer, net, piece):
            self.layer, self.net, self.piece, self.box = layer, net, piece, piece.BBox()

        def has(self, q):
            return self.box.Contains(q) and self.piece.Contains(q)
    areas = [Fill(*f) for f in fills]
    through = [q for _, q in pads if q.GetAttribute() in (p.PAD_ATTRIB_PTH, p.PAD_ATTRIB_NPTH)]

    def walk(t, step=.1):
        a, e = t.GetStart(), t.GetEnd()
        n = max(1, int(math.ceil(mm(t.GetLength()) / step)))
        if t.GetClass() == "PCB_ARC":
            c, r = t.GetCenter(), math.hypot(a.x - t.GetCenter().x, a.y - t.GetCenter().y)
            s, turn = math.atan2(a.y - c.y, a.x - c.x), t.GetAngle().AsRadians()
            return [p.VECTOR2I(int(c.x + r * math.cos(s + turn * i / n)), int(c.y + r * math.sin(s + turn * i / n))) for i in range(n + 1)]
        return [p.VECTOR2I(int(a.x + (e.x - a.x) * i / n), int(a.y + (e.y - a.y) * i / n)) for i in range(n + 1)]
    own_hole = p.FromMM(.4)
    cell, grid = p.FromMM(2), {}                                    # vias sorted into squares of 2 mm
    for v in vias:
        q = v.GetPosition()
        grid.setdefault((q.x // cell, q.y // cell), []).append((q.x, q.y, own_hole + max(v.GetWidth(l) for l in layers if v.IsOnLayer(l)) // 2))
    pin_grid = {}
    for d in through:
        box = d.GetBoundingBox()
        for i in range((box.GetLeft() - own_hole) // cell, (box.GetRight() + own_hole) // cell + 1):
            for j in range((box.GetTop() - own_hole) // cell, (box.GetBottom() + own_hole) // cell + 1):
                pin_grid.setdefault((i, j), []).append(d)

    def at_a_hole(q):                                               # areas keep clear of pins and vias themselves: not a gap in the return path
        i, j = q.x // cell, q.y // cell
        return (any(d.HitTest(q, own_hole) for d in pin_grid.get((i, j), ()))
                or any(math.hypot(q.x - x, q.y - y) < r for a in (i - 1, i, i + 1) for b_ in (j - 1, j, j + 1) for x, y, r in grid.get((a, b_), ())))
    missing, other, on_layer = {}, {}, {}
    for t in tracks:
        on_layer.setdefault(t.GetLayer(), []).append(t)
    for net, ts in by_net.items():
        if ground(net):
            continue
        for t in ts:
            i = layers.index(t.GetLayer())
            around = [layers[j] for j in (i - 1, i + 1) if 0 <= j < len(layers)]
            beside = [f for f in areas if f.layer in around]
            points = walk(t)
            step = mm(t.GetLength()) / max(1, len(points) - 1)
            for q in points:
                seen = {short(f.net) for f in beside if f.has(q)}
                if any(ground(s) for s in seen):
                    continue
                if not seen and at_a_hole(q):
                    continue
                where = (missing if not seen else other).setdefault(net, dict(mm=0, places=[], planes=set()))
                where["mm"] += step
                where["planes"] |= seen or {short(u.GetNetname()) for l in around for u in on_layer.get(l, ()) if u.HitTest(q, p.FromMM(.3))}
                if not where["places"] or math.dist(where["places"][-1][1:], at(q)) > 2:
                    where["places"].append([name(t.GetLayer()), *at(q)])
    tidy = lambda d: {n: dict(mm=round(w["mm"], 1), places=w["places"][:12], **({"planes": sorted(w["planes"])} if w["planes"] else {})) for n, w in sorted(d.items(), key=lambda k: -k[1]["mm"]) if w["mm"] >= .3}  # noqa: E731
    result["no_return"], result["other_plane"] = tidy(missing), tidy(other)

    # supplies: nets with a capacitor to ground
    caps = [(r, q) for r, q in pads if r[0] == "C" and r[1].isdigit()]
    ends = {}
    for r, q in caps:
        ends.setdefault(r.split(".")[0], []).append(q.GetNetname())
    power = {n for n in {q.GetNetname() for _, q in pads} if n and not ground(n) and any(n in e and any(ground(x) for x in e) for e in ends.values())}

    # layer changes
    ground_vias = [v.GetPosition() for v in vias if ground(v.GetNetname())]
    far = lambda q, many: round(min((mm(math.hypot(q.x - g.x, q.y - g.y)) for g in many), default=999), 2)  # noqa: E731
    result["layer_change"] = sorted(([far(v.GetPosition(), ground_vias), v.GetNetname(), *at(v.GetPosition())] for v in vias if not ground(v.GetNetname()) and v.GetNetname() not in power), reverse=True)

    # pairs
    every = {q.GetNetname() for _, q in pads} | set(nets)
    mates = {net: mate for net in sorted(nets) for mate in [fast.partner(net, nets)] if mate}
    result["pairs"] = [dict(nets=[net, mate], mm=[nets[net]["mm"], nets[mate]["mm"]], difference_mm=round(abs(nets[net]["mm"] - nets[mate]["mm"]), 2), vias=[nets[net]["vias"], nets[mate]["vias"]], layers=[nets[net]["layers"], nets[mate]["layers"]]) for net, mate in mates.items()]

    # USB and Ethernet pairs: what pairs.judge needs to know about each line
    sort = lambda *two: next((k for k in (fast.kind(n, opt["usb"], opt["ethernet"], opt["gigabit"]) for n in two) if k), None)  # noqa: E731
    quick = {net: sort(net, mate) for net, mate in mates.items() if sort(net, mate)}

    def flat(t):
        q = walk(t, .25)
        q = q if t.GetClass() == "PCB_ARC" else [q[0], q[-1]]
        return [(name(t.GetLayer()), (mm(u.x), mm(u.y)), (mm(v.x), mm(v.y)), mm(t.GetWidth())) for u, v in zip(q, q[1:])]

    def line(net, mate):
        ts, points = by_net[net], []
        for t in ts:
            i, l = layers.index(t.GetLayer()), t.GetLayer()
            box = t.GetBoundingBox()
            box.Inflate(p.FromMM(1.5))
            others = [(o.GetNetname(), piece) for o in on_layer[l] if o.GetNetname() not in (net, mate) and not ground(o.GetNetname()) and o.GetBoundingBox().Intersects(box) for piece in flat(o)]
            beside = [f for f in areas if f.layer == l and f.net not in (net, mate) and f.box.Intersects(p.BOX2I(box.GetPosition(), box.GetSize()))]
            nodes = walk(t, .25)
            for u, v in zip(nodes, nodes[1:]):
                q = p.VECTOR2I((u.x + v.x) // 2, (u.y + v.y) // 2)
                seen = {layers[j]: [f.net for f in areas if f.layer == layers[j] and f.has(q)] for j in (i - 1, i + 1) if 0 <= j < len(layers)}
                own = min((math.sqrt(f.piece.SquaredDistance(q, False)) for f in beside), default=None)
                near = min(((fast.from_line((mm(q.x), mm(q.y)), a, e) - (mm(t.GetWidth()) + w) / 2, n) for n, (_, a, e, w) in others), default=None)
                points.append(dict(layer=name(l), at=at(q), step=mm(t.GetLength()) / (len(nodes) - 1), width=round(mm(t.GetWidth()), 3), planes=[name(k) for k, n in seen.items() if n],
                                   ground=any(ground(n) for ns in seen.values() for n in ns), hole=not any(seen.values()) and at_a_hole(q),
                                   beside=None if own is None or mm(own) - mm(t.GetWidth()) / 2 > 1.5 else round(mm(own) - mm(t.GetWidth()) / 2, 2), other=None if near is None or near[0] > 1.5 else [round(near[0], 2), near[1]]))
        ends, forks = {}, []                                        # three ways from one point, or an end on the middle of another track
        for t in ts:
            for q in (t.GetStart(), t.GetEnd()):
                ends.setdefault((q.x, q.y), []).append(t.GetLayer())
        for (x, y), here in ends.items():
            middle = [t for t in ts if t.GetLayer() in here and t.HitTest(p.VECTOR2I(x, y)) and all(math.hypot(x - e.x, y - e.y) > t.GetWidth() for e in (t.GetStart(), t.GetEnd()))]
            if len(here) + 2 * len(middle) > 2:
                forks.append([round(mm(x), 2), round(mm(y), 2)])
        return dict(net=net, mm=nets[net]["mm"], vias=nets[net]["vias"], points=points, lines=[piece for t in ts for piece in flat(t)], forks=forks)
    result["fast"] = dict(pairs=[(k, line(net, mates[net]), line(mates[net], net)) for net, k in quick.items()], half=sorted(n for n in every if n and fast.half(n, every)),
                          pads={n: [r for r, q in pads if q.GetNetname() == n] for net in quick for n in (net, mates[net])})

    result.update(layout_rules.measure(p, b, layers, areas, vias, tracks, pads, walk, short, ground, lambda n: fits(opt["noisy"], n), lambda n: fits(opt["quiet"], n), {n for net in quick for n in (net, mates[net])}))

    # quiet lines beside noisy ones
    if opt["quiet"] and opt["noisy"]:
        noisy = [(q, t) for net, ts in by_net.items() if fits(opt["noisy"], net) for t in ts for q in walk(t, .25)]
        quiet = {}
        for net, ts in by_net.items():
            if not fits(opt["quiet"], net):
                continue
            best = {"same layer": (999, ""), "any layer": (999, "")}
            close = 0
            for t in ts:
                points = walk(t, .25)
                for q in points:
                    near = 999
                    for o, u in noisy:
                        d = mm(math.hypot(q.x - o.x, q.y - o.y)) - mm(t.GetWidth() + u.GetWidth()) / 2
                        near = min(near, d)
                        for key, right in (("same layer", u.GetLayer() == t.GetLayer()), ("any layer", True)):
                            if right and d < best[key][0]:
                                best[key] = (round(d, 2), short(u.GetNetname()), name(u.GetLayer()), *at(q))
                    close += mm(t.GetLength()) / max(1, len(points) - 1) if near < 1 else 0
            quiet[net] = dict(best, mm_closer_than_1=round(close, 1))
        result["quiet"] = quiet
        result["noisy_nets"] = sorted(n for n in by_net if fits(opt["noisy"], n))

    # supply pins and their capacitors
    def shape(q, l=None):
        return q.GetEffectiveShape(l if l is not None else next(l for l in layers if q.IsOnLayer(l)))
    pins = []
    for r, q in pads:
        if r[0] == "U" and q.GetNetname() in power and re.search(opt["supply_pin"], q.GetPinFunction() or "", re.I) or r[0] == "U" and q.GetPinType().startswith("power") and q.GetNetname() in power:
            near = []
            for c, k in caps:
                if k.GetNetname() == q.GetNetname() and any(ground(x) for x in ends[c.split(".")[0]]):
                    l = next((l for l in layers if q.IsOnLayer(l) and k.IsOnLayer(l)), None)
                    d = mm(shape(q, l).GetClearance(shape(k, l))) if l is not None else mm(math.hypot(q.GetPosition().x - k.GetPosition().x, q.GetPosition().y - k.GetPosition().y))
                    near.append([round(d, 2), c, "same side" if l is not None else "other side"])
            near.sort()
            pins.append(dict(pin=r, function=q.GetPinFunction(), net=q.GetNetname(), capacitors=near[:3]))
    result["supply_pins"] = sorted(pins, key=lambda k: -(k["capacitors"][0][0] if k["capacitors"] else 999))

    # one via open: a graph of everything that touches, for each net
    lost, open_nets = [], {}
    boxes = lambda s: s.BBox(p.FromMM(.01))  # noqa: E731
    touch = p.FromMM(.001)
    of = {}
    for r, q in pads:
        of.setdefault(q.GetNetname(), []).append(("pad", r, {l: shape(q, l) for l in layers if q.IsOnLayer(l)}))
    for t in tracks:
        of.setdefault(t.GetNetname(), []).append(("track", None, {t.GetLayer(): t.GetEffectiveShape(t.GetLayer())}))
    for v in vias:
        of.setdefault(v.GetNetname(), []).append(("via", at(v.GetPosition()), {l: v.GetEffectiveShape(l) for l in layers if v.IsOnLayer(l)}))
    for l, net, piece in fills:
        of.setdefault(net, []).append(("fill", None, {l: piece}))
    for net, items in of.items():
        if not net or sum(i[0] == "pad" for i in items) < 2:
            continue
        near = [set() for _ in items]
        for l in layers:
            here = [(i, items[i][2][l], items[i][0] == "fill") for i in range(len(items)) if l in items[i][2]]
            here = sorted(((boxes(s).GetLeft(), boxes(s).GetRight(), boxes(s).GetTop(), boxes(s).GetBottom(), i, s, f) for i, s, f in here), key=lambda k: k[:5])
            for a, (_, right, top, bottom, i, s, fi) in enumerate(here):
                for left, _, t2, b2, j, o, fj in here[a + 1:]:
                    if left > right:
                        break
                    if t2 > bottom or b2 < top or (fi and fj):
                        continue
                    if (s.Collide(o, touch) if fi or not fj else o.Collide(s, touch)):
                        near[i].add(j)
                        near[j].add(i)
        # Bridges between pads: a via that is an articulation point with pads on both sides. One pass of depth-first search.
        n = len(items)
        order, low, below, seen_at, total = [0] * n, [0] * n, [0] * n, 0, [int(i[0] == "pad") for i in items]
        parts = []
        for start in range(n):
            if order[start]:
                continue
            seen_at += 1
            order[start] = low[start] = seen_at
            members, stack_ = [start], [(start, -1, iter(sorted(near[start])))]
            below[start] = total[start]
            cut = {}
            while stack_:
                i, parent, todo = stack_[-1]
                j = next(todo, None)
                if j is None:
                    stack_.pop()
                    if parent >= 0:
                        low[parent] = min(low[parent], low[i])
                        below[parent] += below[i]
                        if low[i] >= order[parent]:
                            cut.setdefault(parent, []).append(i)
                elif not order[j]:
                    seen_at += 1
                    order[j] = low[j] = seen_at
                    below[j] = total[j]
                    members.append(j)
                    stack_.append((j, i, iter(sorted(near[j]))))
                elif j != parent:
                    low[i] = min(low[i], order[j])
            parts.append([items[i][1] for i in members if items[i][0] == "pad"])
            whole = set(members)
            for i, children in cut.items():
                if items[i][0] != "via":
                    continue
                pieces, left = [], whole - {i}
                while left:
                    todo_, piece = [left.pop()], []
                    while todo_:
                        k = todo_.pop()
                        piece.append(k)
                        new = near[k] & left
                        left -= new
                        todo_ += new
                    names = sorted(items[k][1] for k in piece if items[k][0] == "pad")
                    if names:
                        pieces.append(names)
                pieces.sort(key=len)
                if len(pieces) > 1:
                    lost.append(dict(net=net, at=items[i][1], cut_off=sorted(sum(pieces[:-1], []))))
        parts = sorted((q for q in parts if q), key=len)
        if len(parts) > 1:
            open_nets[net] = [q[:6] for q in parts[:-1]]
    kind = lambda n: "supply" if n in power else "ground" if ground(n) else "signal"  # noqa: E731
    result["single_vias"] = sorted((dict(q, kind=kind(q["net"])) for q in lost), key=lambda k: ("supply ground signal".split().index(k["kind"]), k["net"], k["at"]))
    result["supplies"] = sorted(power)
    result["open"], result["vias"] = open_nets, len(vias)
    Path(out).write_text(json.dumps(result, indent=1), encoding="utf-8")


def rows_of(pcb):
    """(name, text) of each layer in the board file's stackup. Read from the text: pcbnew's Python does not hand the stackup out."""
    m = re.search(r"\n\t\t\(stackup\n(.*?)\n\t\t\)", Path(pcb).read_text(encoding="utf-8"), re.S)
    return re.findall(r'\(layer "([^"]+)"(.*?)(?=\n\t\t\t\(layer |\Z)', m[1], re.S) if m else []


def layer_data(pcb):
    """The stackup from top to bottom for pairs.impedance; empty if the file has none."""
    out = []
    for name, body in rows_of(pcb):
        kind = next((k for k, word in (("copper", '"copper"'), ("mask", "Solder Mask"), ("dielectric", '"prepreg"'), ("dielectric", '"core"')) if word in body), None)
        thick, er = ([float(v) for v in re.findall(rf"\({word} ([\d.]+)", body)] for word in ("thickness", "epsilon_r"))
        if kind and (kind != "mask" or sum(thick)):                 # a layer of several sheets: the average of their epsilon_r
            out.append(dict(name=name, type=kind, mm=sum(thick), er=sum(t * e for t, e in zip(thick, er)) / sum(thick) if er and len(er) == len(thick) and sum(thick) else None))
    return out


def stackup(pcb):
    """(copper thickness by layer in um, thickness of everything between two copper layers in mm) from the board file; empty if it has none."""
    rows, copper, between, last = rows_of(pcb), {}, {}, None
    for name, body in rows:
        thick = sum(float(t) for t in re.findall(r"\(thickness ([\d.]+)", body))
        if '(type "copper")' in body:
            copper[name], last = round(thick * 1000, 2), name
        elif last and "dielectric" in name:
            between[last] = round(between.get(last, 0) + thick, 4)
    return {k: v for k, v in copper.items() if v}, between


def review(pcb, ground=GROUND, quiet=None, noisy=None, supply_pin=r"^(A|D|P|IO|O|E)?V(DD|CC|IN|OUT|REF|S|BAT|BUS|\+)|^V\+|^REF(P|IN|\+)|^(IN|OUT)(_?\d+)?$", usb=None, ethernet=None, gigabit=False):
    from tools.kicad_cli import KiCad, host
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.json"
        opt = json.dumps(dict(ground=ground, quiet=quiet, noisy=noisy, supply_pin=supply_pin, copper=stackup(pcb)[0], usb=usb, ethernet=ethernet, gigabit=gigabit))
        r = subprocess.run([str(host.python(KiCad(log="logs/pcb-route-review.jsonl").executable)), str(Path(__file__).resolve()), "--worker", str(Path(pcb).resolve()), opt, str(out)], capture_output=True, text=True)
        if r.returncode or not out.exists():
            raise RuntimeError((r.stderr or r.stdout)[-1500:])
        result = json.loads(out.read_text(encoding="utf-8"))
    from . import pairs
    raw, layers = result.pop("fast"), layer_data(pcb)
    result["fast_pairs"], result["half_pairs"] = [pairs.judge(*q, layers) for q in raw["pairs"]], raw["half"]
    pairs.in_a_row(result["fast_pairs"], raw["pads"])
    return result


def show(r, few=12):
    from . import layout_rules
    def part(title, rows):
        print(f"\n{title}" + ("" if rows else ": none"))
        for row in rows[:few]:
            print("  " + row)
        if len(rows) > few:
            print(f"  … and {len(rows) - few} more, see the JSON file")
    dist = lambda q: f"{q[0]} mm {q[1]}" if q[1] else "none"  # noqa: E731
    place = lambda q: f"{q[0]} ({q[1]}, {q[2]})"  # noqa: E731
    print(f"{len(r['nets'])} routed nets, {r['vias']} vias, layers {', '.join(r['layers'])}" + ("" if r["stackup_in_file"] else "; no layer data in the file, 35 um copper ASSUMED"))
    part("Nets that are NOT in one piece", [f"{n}: {q}" for n, q in r["open"].items()])
    part("Tracks without a filled area on the next layer", [f"{n}: {w['mm']} mm, first at {place(w['places'][0])}" + (f", crosses the track of {', '.join(w['planes'])}" if w.get("planes") else "") for n, w in r["no_return"].items()])
    part("Tracks over an area that is not ground", [f"{n}: {w['mm']} mm over {', '.join(w['planes'])}, first at {place(w['places'][0])}" for n, w in r["other_plane"].items()])
    part("Signal vias, farthest from a ground via first", [f"{d} mm  {n} ({x}, {y})" for d, n, x, y in r["layer_change"]])
    part("Supplies, narrowest trace first (is it enough? --currents)", [f"{n}: {q['narrowest_mm']} mm at its narrowest, {q['mm']} mm long, {q['vias']} vias" for n, q in sorted(((n, r["nets"][n]) for n in r["supplies"] if n in r["nets"]), key=lambda k: k[1]["narrowest_mm"])])
    for q in r["fast_pairs"]:
        ohm = "; ".join(f"{p['ohm']:.0f} ohm on {p['layer']} ({p['mm']} mm, trace {p['width_mm']:g}, gap {p['gap_mm']:g})" for p in q["pieces"] if p["ohm"]) or "impedance unknown"
        print(f"\n{q['kind']} pair {q['nets'][0]} / {q['nets'][1]}: " + (f"{len(q['problems'])} LIMITS BROKEN" if q["problems"] else "within its limits") + f"\n  {q['mm'][0]} and {q['mm'][1]} mm, difference {q['difference_mm']}; vias {q['vias'][0]} and {q['vias'][1]}; {ohm}")
        for text in q["problems"]:
            print("  - " + text)
    if not r["fast_pairs"]:
        print("\nUSB and Ethernet pairs: none found by name. If the board has some, name them with --usb or --ethernet")
    part("NOT CHECKED: named like one line of a data pair, but no net has the matching name. Rename the two nets", [f"{n}" for n in r["half_pairs"]])
    part("All pairs", [f"{q['nets'][0]} / {q['nets'][1]}: {q['mm'][0]} and {q['mm'][1]} mm, difference {q['difference_mm']}; vias {q['vias'][0]} and {q['vias'][1]}" for q in r["pairs"]])
    layout_rules.show(r, part)
    if "quiet" in r:
        part("Quiet lines, nearest noisy line", [f"{n}: same layer {dist(w['same layer'])}; any layer {dist(w['any layer'])}; {w['mm_closer_than_1']} mm of it closer than 1 mm" for n, w in sorted(r["quiet"].items(), key=lambda k: k[1]["any layer"][0])])
    part("Supply pins, farthest capacitor first", [f"{q['pin']} {q['function']} ({q['net']}): " + ("; ".join(f"{c} {d} mm" + (" on the other side" if s == "other side" else "") for d, c, s in q["capacitors"]) or "NO capacitor to ground on this net") for q in r["supply_pins"]])
    for kind in ("supply", "ground", "signal"):
        part(f"Single vias, {kind}: what is cut off if one is open", [f"{q['net']} ({q['at'][0]}, {q['at'][1]}): {' '.join(q['cut_off'])[:120]}" for q in r["single_vias"] if q["kind"] == kind])


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("board")
    a.add_argument("--ground", default=GROUND)
    a.add_argument("--quiet")
    a.add_argument("--noisy")
    a.add_argument("--currents")
    a.add_argument("--usb")
    a.add_argument("--ethernet")
    a.add_argument("--gigabit", action="store_true")
    a.add_argument("--json")
    a = a.parse_args()
    r = review(a.board, a.ground, a.quiet, a.noisy, usb=a.usb, ethernet=a.ethernet, gigabit=a.gigabit)
    show(r)
    if a.currents:
        from . import currents
        r["currents"] = currents.run(a.board, json.loads(Path(a.currents).read_text(encoding="utf-8")))
        print("\nCURRENTS")
        currents.show(r["currents"])
    if a.json:
        Path(a.json).write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(sys.argv[2], json.loads(sys.argv[3]), sys.argv[4])
    else:
        main()
