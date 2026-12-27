"""Are the traces, vias and copper areas of a board wide enough for their current? Finds how the current really divides, then heat and voltage loss.

    python -m tools.pcb.currents <board.kicad_pcb> <currents.json> [--json FILE]          needs KiCad and numpy; changes nothing in the board

currents.json
  nets        {net: {"amps": {"U3.5": 1.9, "J2.1": -1.9}, "max_drop_mV": 50}}     plus: the current enters the net's copper at this pin, minus: it leaves.
              The sum must be zero. For heat give the effective (rms) current, for the voltage loss the highest.
              {net: {"amps": 1.9}}  without pins: every trace and via is taken to carry all of it. Quick, but lists thin side branches too.
              Names with or without the sheet path. Do not forget the way back through ground.
  rise_C      how much warmer than the board around it a trace may get, default 10
  copper_um   {"In1.Cu": 15.2}: thickness by layer. Without it the board file's own data count, else 35 um, which is said to be ASSUMED.
              Inner layers are often only half as thick: ask the factory's stackup.
  plating_um  copper in the vias, default 18 (ASSUMED: the factory says)

How: traces are resistors of their real width and length, vias barrels, filled areas a grid of 0.2 mm; pads count as one piece of metal each. The network is
solved for the currents. Heat after IPC-2221: I = k dT^0.44 A^0.725 (A in square mils; k 0.048 outside, 0.024 inside and in vias), made for long traces
from about 0.5 to 35 A and 10 to 100 C; short pieces stay cooler. In an area the narrowest place counts, with the width of the copper there.
Resistance at 20 C; at 60 C it is 16 % higher. The tracks and the SAVED zone fills count: fill the zones first.
Not covered: heat of the parts beside it (thermal-sim), short pulses and fuses, skin effect, thinning by etching."""
import argparse
import json
import math
from pathlib import Path

RHO, CELL, SUB = 1.72e-8, 0.2, 4            # ohm m at 20 C; mm; finer squares per cell and side
MIL2 = 0.0254 ** 2                          # mm2

DUMP = r"""
import json, math, sys, pcbnew as p
b = p.LoadBoard(sys.argv[1]); want = set(json.loads(sys.argv[3])); mm = lambda v: round(v / 1e6, 5); at = lambda v: [mm(v.x), mm(v.y)]
layers = list(b.GetEnabledLayers().CuStack()); name = b.GetLayerName; short = lambda n: n.rsplit("/", 1)[-1]
ring = lambda c: [[mm(c.CPoint(i).x), mm(c.CPoint(i).y)] for i in range(c.PointCount())]
every = sorted({q.GetNetname() for q in b.GetPads()} - {""}); nets = {w: [n for n in every if n == w] or [n for n in every if short(n) == w] for w in want}
out = dict(layers=[name(l) for l in layers], nets=nets, pads=[], tracks=[], vias=[], fills=[], depth=mm(b.GetDesignSettings().GetBoardThickness())); take = {n for v in nets.values() for n in v}
for f in b.GetFootprints():
    for q in f.Pads():
        if q.GetNetname() not in take or not q.GetNumber(): continue
        shapes = {}
        for l in layers:
            if q.IsOnLayer(l):
                s = p.SHAPE_POLY_SET(); q.TransformShapeToPolygon(s, l, 0, 5000, p.ERROR_INSIDE); shapes[name(l)] = [ring(s.Outline(i)) for i in range(s.OutlineCount())]
        out["pads"].append(dict(pad=f.GetReference() + "." + q.GetNumber(), net=q.GetNetname(), shapes=shapes))
for t in b.GetTracks():
    if t.GetNetname() not in take: continue
    if t.GetClass() == "PCB_VIA":
        on = [l for l in layers if t.IsOnLayer(l)]; out["vias"].append(dict(net=t.GetNetname(), at=at(t.GetPosition()), layers=[name(l) for l in on], size=mm(min(t.GetWidth(l) for l in on)), drill=mm(t.GetDrillValue())))
        continue
    pts = [t.GetStart(), t.GetEnd()]
    if t.GetClass() == "PCB_ARC":
        c = t.GetCenter(); r = math.hypot(pts[0].x - c.x, pts[0].y - c.y); s, turn = math.atan2(pts[0].y - c.y, pts[0].x - c.x), t.GetAngle().AsRadians(); n = max(2, int(abs(turn) / .15) + 1)
        pts = [pts[0], *[p.VECTOR2I(int(c.x + r * math.cos(s + turn * i / n)), int(c.y + r * math.sin(s + turn * i / n))) for i in range(1, n)], pts[1]]
    out["tracks"] += [dict(net=t.GetNetname(), layer=t.GetLayerName(), a=at(u), b=at(v), width=mm(t.GetWidth())) for u, v in zip(pts, pts[1:])]
for z in b.Zones():
    if z.GetIsRuleArea() or z.GetNetname() not in take: continue
    for l in layers:
        if z.IsOnLayer(l):
            s = z.GetFilledPolysList(l); out["fills"] += [dict(net=z.GetNetname(), layer=name(l), rings=[ring(s.Outline(i)), *[ring(s.Hole(i, k)) for k in range(s.HoleCount(i))]]) for i in range(s.OutlineCount())]
json.dump(out, open(sys.argv[2], "w"))
"""


# ---- rules of thumb of IPC-2221 ----
def rise(amps, area, inside):
    """Degrees above the board around it, for a long trace with this cross-section in mm2."""
    return (abs(amps) / ((0.024 if inside else 0.048) * (area / MIL2) ** 0.725)) ** (1 / 0.44)


def area_for(amps, degrees, inside):
    """Cross-section in mm2 that stays at this rise."""
    return (abs(amps) / ((0.024 if inside else 0.048) * degrees ** 0.44)) ** (1 / 0.725) * MIL2


def barrel(drill, plating):
    return math.pi * (drill + plating) * plating


# ---- geometry ----
def raster(rings, x0, y0, nx, ny, h):
    """True where the middle of a square lies inside an odd number of rings (holes, and KiCad's slits to them)."""
    import numpy as np
    flips = np.zeros((ny, nx + 1), np.int32)
    for ring in rings:
        p = np.asarray(ring, float)
        q = np.roll(p, -1, axis=0)
        up = p[:, 1] > q[:, 1]
        a, b = np.where(up[:, None], q, p), np.where(up[:, None], p, q)
        first = np.clip(np.ceil((a[:, 1] - y0) / h - 0.5), 0, ny).astype(int)
        last = np.clip(np.ceil((b[:, 1] - y0) / h - 0.5), 0, ny).astype(int)
        n = last - first
        k = np.repeat(np.arange(len(p)), n)
        rows = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + first[k]
        x = a[k, 0] + (y0 + (rows + 0.5) * h - a[k, 1]) * (b[k, 0] - a[k, 0]) / (b[k, 1] - a[k, 1])
        np.add.at(flips, (rows, np.clip(np.ceil((x - x0) / h - 0.5), 0, nx).astype(int)), 1)
    return (np.cumsum(flips, axis=1)[:, :nx] % 2).astype(bool)


def local_width(copper, h, most):
    """For each square: twice the distance to the nearest edge, in mm; right in the middle of a strip. 0 outside, `most` if wider."""
    import numpy as np
    left, width, k = np.pad(copper, 1), np.zeros(copper.shape, np.float32), 0
    while left.any() and (2 * k + 1) * h < most:
        k += 1
        width[left[1:-1, 1:-1]] = (2 * k - 1) * h
        near = left[:-2, 1:-1] & left[2:, 1:-1] & left[1:-1, :-2] & left[1:-1, 2:]
        if k % 2:                                           # turns of a square and a diamond: nearly a circle
            near &= left[:-2, :-2] & left[2:, 2:] & left[:-2, 2:] & left[2:, :-2]
        left[1:-1, 1:-1] &= near
    width[left[1:-1, 1:-1]] = most
    return width


def inside(point, rings):
    odd = False
    x, y = point
    for r in rings:
        for (x1, y1), (x2, y2) in zip(r, r[1:] + r[:1]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                odd = not odd
    return odd


def from_line(p, a, b):
    """(distance of p to the line from a to b, how far along, 0 to 1)"""
    d = (b[0] - a[0], b[1] - a[1])
    n = d[0] ** 2 + d[1] ** 2
    t = max(0.0, min(1.0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1]) / n)) if n else 0.0
    return math.dist(p, (a[0] + t * d[0], a[1] + t * d[1])), t


def near_shape(p, rings, gap):
    return inside(p, rings) or any(from_line(p, u, v)[0] <= gap for r in rings for u, v in zip(r, r[1:] + r[:1]))


# ---- one net ----
class Net:
    """The copper of one net as a network of resistors."""
    def __init__(self, board, net, copper, plating):
        import numpy as np
        self.np, self.net, self.um = np, net, copper
        self.layers = board["layers"]
        pick = lambda k: [q for q in board[k] if q["net"] == net]  # noqa: E731
        self.pads, self.tracks, self.vias, fills = pick("pads"), [t for t in pick("tracks") if math.dist(t["a"], t["b"]) > 1e-6], pick("vias"), pick("fills")
        self.parent, self.edges = [], []                    # nodes joined without resistance; (node, node, ohm, what)
        self.pad_node, self.areas = {}, {}
        for q in self.pads:                                 # pads of one name belong together only through copper; each is a node
            self.pad_node.setdefault(q["pad"], []).append(self.new())
        node = {id(q): self.pad_node[q["pad"]][i] for name in self.pad_node for i, q in enumerate([q for q in self.pads if q["pad"] == name])}

        for layer in {f["layer"] for f in fills}:
            rings = [r for f in fills if f["layer"] == layer for r in f["rings"]]
            pieces = [f["rings"] for f in fills if f["layer"] == layer]
            x, y = [[f(c[i] for r in rings for c in r) for f in (min, max)] for i in (0, 1)]
            nx, ny = (int(math.ceil((v[1] - v[0]) / CELL)) + 1 for v in (x, y))
            fine = np.zeros((ny * SUB, nx * SUB), bool)
            for p in pieces:
                fine |= raster(p, x[0], y[0], nx * SUB, ny * SUB, CELL / SUB)
            blocks = fine.reshape(ny, SUB, nx, SUB)
            share = blocks.mean(axis=(1, 3))
            number = np.full((ny, nx), -1)
            number[share > 0] = self.new(int((share > 0).sum())) + np.arange((share > 0).sum())
            right = (blocks[:, :, :-1, -1] & blocks[:, :, 1:, 0]).mean(axis=1)              # part of the common side that is copper
            down = (blocks[:-1, -1, :, :] & blocks[1:, 0, :, :]).mean(axis=2)
            self.areas[layer] = dict(x=x[0], y=y[0], number=number, share=share, fine=fine, right=right, down=down, sheet=RHO / (copper[layer] * 1e-6))

        self.via_node = []
        order = {n: i for i, n in enumerate(self.layers)}
        depth = board.get("depth", 1.6)
        for v in self.vias:
            on = sorted(v["layers"], key=order.get)
            nodes = {l: self.new() for l in on}
            self.via_node.append(nodes)
            for a, b in zip(on, on[1:]):
                gaps = [board.get("between", {}).get(l) for l in self.layers[order[a]:order[b]]]
                length = sum(gaps) if all(gaps) else depth * (order[b] - order[a]) / max(1, len(self.layers) - 1)       # else evenly spaced
                self.edges.append((nodes[a], nodes[b], RHO * length * 1e-3 / (barrel(v["drill"], plating / 1e3) * 1e-6), ("via", v, a, b)))
            for l in on:
                self.join_disc(nodes[l], l, v["at"], v["size"] / 2)
        for q in self.pads:
            for l, rings in q["shapes"].items():
                self.join_shape(node[id(q)], l, rings)
                for v, nodes in zip(self.vias, self.via_node):
                    if l in nodes and near_shape(v["at"], rings, v["size"] / 2):
                        self.join(node[id(q)], nodes[l])
        for i, q in enumerate(self.pads):                   # pads that lie on each other
            for o in self.pads[:i]:
                if any(l in o["shapes"] and any(near_shape(c, o["shapes"][l], 1e-3) for r in rings for c in r) for l, rings in q["shapes"].items()):
                    self.join(node[id(q)], node[id(o)])

        cuts = [dict() for _ in self.tracks]                # for each track: {how far along: node}
        def cut(k, t):  # noqa: E306
            t = round(t, 6)
            if t not in cuts[k]:
                cuts[k][t] = self.new()
            return cuts[k][t]
        for k, t in enumerate(self.tracks):
            a, b, w, l = t["a"], t["b"], t["width"], t["layer"]
            length = math.dist(a, b)
            box = min(a[0], b[0]) - w, max(a[0], b[0]) + w, min(a[1], b[1]) - w, max(a[1], b[1]) + w
            cut(k, 0), cut(k, 1)
            for m, o in enumerate(self.tracks):
                if m == k or o["layer"] != l or min(o["a"][0], o["b"][0]) - o["width"] > box[1] or max(o["a"][0], o["b"][0]) + o["width"] < box[0] or min(o["a"][1], o["b"][1]) - o["width"] > box[3] or max(o["a"][1], o["b"][1]) + o["width"] < box[2]:
                    continue
                for end, where in ((o["a"], 0), (o["b"], 1)):
                    d, s = from_line(end, a, b)
                    if d <= max(w, o["width"]) / 2 + 1e-4:
                        self.join(cut(k, s), cut(m, where))
                if m < k and (x := crossing(a, b, o["a"], o["b"])):
                    self.join(cut(k, x[0]), cut(m, x[1]))
            for v, nodes in zip(self.vias, self.via_node):
                d, s = from_line(v["at"], a, b)
                if l in nodes and d <= (w + v["size"]) / 2:
                    self.join(cut(k, s), nodes[l])
            steps = [i / n for n in [max(1, int(math.ceil(length / 0.1)))] for i in range(n + 1)]
            point = lambda s: (a[0] + s * (b[0] - a[0]), a[1] + s * (b[1] - a[1]))  # noqa: E731
            for q in self.pads:
                if l in q["shapes"] and any(min(c[0] for c in r) <= box[1] and max(c[0] for c in r) >= box[0] and min(c[1] for c in r) <= box[3] and max(c[1] for c in r) >= box[2] for r in q["shapes"][l]):
                    on = [s for s in steps if near_shape(point(s), q["shapes"][l], 1e-3)] or [s for s in steps if near_shape(point(s), q["shapes"][l], w / 2 * 0.9)]
                    if on:                                  # the pad joins everything between the first and the last point on it
                        self.join(cut(k, on[0]), node[id(q)])
                        self.join(cut(k, on[-1]), node[id(q)])
            if l in self.areas:
                for s in steps:
                    c = self.cell(l, point(s))
                    if c is not None:
                        self.join(cut(k, s), c)
        for k, t in enumerate(self.tracks):                 # only now: a later track that crosses an earlier one cuts that one too
            a, b, w, l = t["a"], t["b"], t["width"], t["layer"]
            length = math.dist(a, b)
            point = lambda s: (a[0] + s * (b[0] - a[0]), a[1] + s * (b[1] - a[1]))  # noqa: E731
            for (s, i), (u, j) in zip(sorted(cuts[k].items()), sorted(cuts[k].items())[1:]):
                middle = point((s + u) / 2)
                if l in self.areas and self.cell(l, middle) is not None:
                    continue                                # this copper is in the filled area already
                self.edges.append((i, j, max(1e-9, RHO * (u - s) * length * 1e-3 / (w * 1e-3 * copper[l] * 1e-6)), ("track", t, point(s), point(u))))

    def new(self, many=1):
        first = len(self.parent)
        self.parent.extend(range(first, first + many))
        return first

    def root(self, i):
        while self.parent[i] != i:
            self.parent[i] = i = self.parent[self.parent[i]]
        return i

    def join(self, i, j):
        self.parent[self.root(int(i))] = self.root(int(j))

    def cell(self, layer, p):
        """Number of the square of the filled area under a point, None beside the copper."""
        g = self.areas[layer]
        i, j = int((p[1] - g["y"]) / CELL * SUB), int((p[0] - g["x"]) / CELL * SUB)
        if p[1] < g["y"] or p[0] < g["x"] or i >= g["fine"].shape[0] or j >= g["fine"].shape[1] or not g["fine"][i, j]:
            return None
        return int(g["number"][i // SUB, j // SUB])

    def join_disc(self, node, layer, centre, radius):
        n = 24
        self.join_shape(node, layer, [[[centre[0] + radius * math.cos(2 * math.pi * i / n), centre[1] + radius * math.sin(2 * math.pi * i / n)] for i in range(n)]])

    def join_shape(self, node, layer, rings):
        """Everything of the filled area that lies under this metal."""
        if layer not in self.areas:
            return
        np, g = self.np, self.areas[layer]
        h, (ny, nx) = CELL / SUB, g["fine"].shape           # only the window around this metal
        (x0, x1), (y0, y1) = ([f(c[k] for r in rings for c in r) for f in (min, max)] for k in (0, 1))
        j0, j1, i0, i1 = max(0, int((x0 - g["x"]) / h) - 1), min(nx, int((x1 - g["x"]) / h) + 2), max(0, int((y0 - g["y"]) / h) - 1), min(ny, int((y1 - g["y"]) / h) + 2)
        if j0 >= j1 or i0 >= i1:
            return
        i, j = np.nonzero(raster(rings, g["x"] + j0 * h, g["y"] + i0 * h, j1 - j0, i1 - i0, h) & g["fine"][i0:i1, j0:j1])
        i, j = i + i0, j + j0
        for c in np.unique(g["number"][i // SUB, j // SUB]):
            self.join(node, c)

    def solve(self, amps):
        """amps: {pin: A}. Fills self.volts (by root) and the current of each edge."""
        np = self.np
        root = np.array([self.root(i) for i in range(len(self.parent))])
        ei, ej, g, kind = [np.array([root[e[0]] for e in self.edges], int)], [np.array([root[e[1]] for e in self.edges], int)], [np.array([1 / e[2] for e in self.edges], float)], []
        for layer, a in self.areas.items():
            for first, second, part in ((a["number"][:, :-1], a["number"][:, 1:], a["right"]), (a["number"][:-1], a["number"][1:], a["down"])):
                on = part > 0
                ei.append(root[first[on]])
                ej.append(root[second[on]])
                g.append(part[on] / a["sheet"])
        ei, ej, g = map(np.concatenate, (ei, ej, g))
        n = len(root)
        b = np.zeros(n)
        for pin, i in amps.items():
            nodes = self.pad_node[pin]
            for k in nodes:                                 # several pads with one number: the current divides evenly between them
                b[root[k]] += i / len(nodes)
        # only what hangs together with the pins that carry current
        mark = np.zeros(n, bool)
        mark[root[self.pad_node[next(iter(amps))][0]]] = True
        order = ei != ej
        ei_, ej_, g_ = ei[order], ej[order], g[order]
        while True:
            both = mark[ei_] | mark[ej_]
            before = int(mark.sum())
            mark[ei_[both]] = mark[ej_[both]] = True
            if int(mark.sum()) == before:
                break
        lost = [p for p in amps if not all(mark[root[k]] for k in self.pad_node[p])]
        if lost:
            raise ValueError(f"{self.net}: no copper between {next(iter(amps))} and {', '.join(lost)}")
        keep = mark[ei_]
        ids = np.full(n, -1)
        ids[mark] = np.arange(mark.sum())
        i, j, c, rhs, m = ids[ei_[keep]], ids[ej_[keep]], g_[keep], b[mark], int(mark.sum())
        diag = np.bincount(i, c, m) + np.bincount(j, c, m)
        x = np.zeros(m)
        if m > 1:
            r, z = rhs.copy(), rhs / diag
            p, rz = z.copy(), float(rhs @ (rhs / diag))
            goal = 1e-7 * np.linalg.norm(rhs)
            for _ in range(60000):
                d = c * (p[i] - p[j])
                q = np.bincount(i, d, m) - np.bincount(j, d, m)
                alpha = rz / float(p @ q)
                x += alpha * p
                r -= alpha * q
                if np.linalg.norm(r) < goal:
                    break
                z = r / diag
                new = float(r @ z)
                p = z + new / rz * p
                rz = new
            else:
                raise ArithmeticError(f"{self.net}: no solution")
        volts = np.full(n, np.nan)
        volts[mark] = x
        self.volts, self.root_of = volts, root
        return self

    def at(self, pin):
        return float(self.np.mean([self.volts[self.root_of[k]] for k in self.pad_node[pin]]))

    def flows(self):
        """[(A, what)] for the traces and vias."""
        v = self.np.nan_to_num(self.volts)
        return [(abs(v[self.root_of[i]] - v[self.root_of[j]]) / r, what) for i, j, r, what in self.edges]

    def narrowest(self, total):
        """For each layer with a filled area: (rise, x, y, width, A) of the place that gets warmest."""
        np, out = self.np, {}
        for layer, a in self.areas.items():
            n, v = a["number"], np.nan_to_num(self.volts)
            if not np.isfinite(self.volts[self.root_of[n[n >= 0]]]).any():
                continue
            u = np.where(n >= 0, v[self.root_of[n]], 0)
            fx, fy = np.zeros((n.shape[0], n.shape[1] + 1)), np.zeros((n.shape[0] + 1, n.shape[1]))
            fx[:, 1:-1], fy[1:-1] = (u[:, :-1] - u[:, 1:]) * a["right"] / a["sheet"], (u[:-1] - u[1:]) * a["down"] / a["sheet"]
            per_mm = np.hypot(fx[:, :-1] + fx[:, 1:], fy[:-1] + fy[1:]) / 2 / CELL / np.maximum(a["share"], 0.25)
            small = local_width(a["fine"], CELL / SUB, 3.0).reshape(n.shape[0], SUB, n.shape[1], SUB).max(axis=(1, 3))
            width = np.where(small >= 3.0, np.maximum(3.0, local_width(a["share"] > 0.5, CELL, 40.0)), small)
            amps = np.minimum(per_mm * width, total)        # never more than all of it: close to a via the lines are crowded, not the strip
            with np.errstate(divide="ignore", invalid="ignore"):
                t = np.where(width > 0, (amps / ((0.024 if self.inner(layer) else 0.048) * (np.maximum(width, 1e-6) * self.um[layer] * 1e-3 / MIL2) ** 0.725)) ** (1 / 0.44), 0)
            i, j = np.unravel_index(np.argmax(t), t.shape)
            out[layer] = (float(t[i, j]), round(a["x"] + (j + 0.5) * CELL, 2), round(a["y"] + (i + 0.5) * CELL, 2), float(width[i, j]), float(amps[i, j]))
        return out

    def inner(self, layer):
        return layer not in (self.layers[0], self.layers[-1])


def crossing(a, b, c, d):
    """Where two lines cross in the middle: (how far along the first, along the second)."""
    p, q = (b[0] - a[0], b[1] - a[1]), (d[0] - c[0], d[1] - c[1])
    n = p[0] * q[1] - p[1] * q[0]
    if abs(n) < 1e-9:
        return None
    s, t = ((c[0] - a[0]) * q[1] - (c[1] - a[1]) * q[0]) / n, ((c[0] - a[0]) * p[1] - (c[1] - a[1]) * p[0]) / n
    return (s, t) if 0 < s < 1 and 0 < t < 1 else None


# ---- the check ----
def check(board, spec):
    allowed, plating = spec.get("rise_C", 10), spec.get("plating_um", 18)
    copper = {l: spec.get("copper_um", {}).get(l, board["copper"].get(l, 35)) for l in board["layers"]}
    assumed = [l for l in board["layers"] if l not in spec.get("copper_um", {}) and l not in board["copper"]]
    out = dict(copper_um=copper, copper_assumed=assumed, plating_um=plating, rise_C=allowed, nets={}, problems=[])
    inner = lambda l: l not in (board["layers"][0], board["layers"][-1])  # noqa: E731
    for name, want in spec["nets"].items():
        found = board["nets"].get(name, [])
        if len(found) != 1:
            raise ValueError(f"{name}: {'no such net' if not found else 'several nets, give the whole name: ' + ', '.join(found)}")
        net, amps = found[0], want["amps"]
        r = out["nets"][net] = dict(traces=[], vias=[])
        if isinstance(amps, dict):
            if abs(sum(amps.values())) > 0.01 * max(map(abs, amps.values())):
                raise ValueError(f"{name}: {sum(amps.values()):+.4g} A too much; what enters the copper must also leave it")
            known = {q["pad"] for q in board["pads"] if q["net"] == net}
            if set(amps) - known:
                raise ValueError(f"{name}: {', '.join(sorted(set(amps) - known))} not on this net")
            total = sum(i for i in amps.values() if i > 0)
            n = Net(board, net, copper, plating).solve(amps)
            flows = n.flows()
            source = max(amps, key=amps.get)
            r["drop_mV"] = {p: round((n.at(source) - n.at(p)) * 1e3, 3) for p in amps if p != source}
            r["from"], r["loss_mW"] = source, round(sum(i * n.at(p) for p, i in amps.items()) * 1e3, 3)
            worst = max(r["drop_mV"].values(), key=abs, default=0)
            if "max_drop_mV" in want and abs(worst) > want["max_drop_mV"]:
                out["problems"].append(f"{net}: loses {worst:.4g} mV, {want['max_drop_mV']} allowed")
            r["areas"] = {l: dict(rise_C=round(t, 1), at=[x, y], width_mm=round(w, 2), amps=round(i, 3)) for l, (t, x, y, w, i) in n.narrowest(total).items()}
            for l, a in r["areas"].items():
                if a["rise_C"] > allowed:
                    out["problems"].append(f"{net}: narrow place in the filled area on {l} at ({a['at'][0]}, {a['at'][1]}): {a['amps']} A through {a['width_mm']} mm, about {a['rise_C']} C warmer")
        else:
            flows = [(amps, ("track", t, t["a"], t["b"])) for t in board["tracks"] if t["net"] == net] + [(amps, ("via", v, None, None)) for v in board["vias"] if v["net"] == net]
            r["taken"] = f"every trace and via carries all of {amps} A"
        for i, (kind, q, a, b) in flows:
            if kind == "track":
                area = q["width"] * copper[q["layer"]] * 1e-3
                r["traces"].append(dict(layer=q["layer"], a=[round(c, 2) for c in a], b=[round(c, 2) for c in b], width_mm=q["width"], amps=round(i, 4), rise_C=round(rise(i, area, inner(q["layer"])), 1), needs_mm=round(area_for(i, allowed, inner(q["layer"])) / copper[q["layer"]] * 1e3, 2)))
            else:
                r["vias"].append(dict(at=q["at"], drill_mm=q["drill"], amps=round(i, 4), rise_C=round(rise(i, barrel(q["drill"], plating / 1e3), True), 1)))
        for key in ("traces", "vias"):
            r[key].sort(key=lambda q: -q["rise_C"])
        for q in r["traces"]:
            if q["rise_C"] > allowed:
                out["problems"].append(f"{net}: trace on {q['layer']} from ({q['a'][0]}, {q['a'][1]}) to ({q['b'][0]}, {q['b'][1]}): {q['amps']} A through {q['width_mm']} mm, about {q['rise_C']} C warmer; {q['needs_mm']} mm needed")
        seen = set()
        for q in r["vias"]:
            if q["rise_C"] > allowed and tuple(q["at"]) not in seen:
                seen.add(tuple(q["at"]))
                out["problems"].append(f"{net}: via at ({q['at'][0]}, {q['at'][1]}), hole {q['drill_mm']} mm: {q['amps']} A, about {q['rise_C']} C warmer")
    return out


def run(pcb, spec):
    from .jlcpcb import in_kicad
    from .route_review import stackup
    board = in_kicad(DUMP, Path(pcb).resolve(), json.dumps(sorted(spec["nets"])))
    board["copper"], board["between"] = stackup(pcb)
    return check(board, spec)


def show(r):
    if r["copper_assumed"]:
        print(f"ASSUMED: {r['copper_um'][r['copper_assumed'][0]]} um copper on {', '.join(r['copper_assumed'])}. Inner layers are often only 15 to 18 um: give copper_um")
    print(f"Copper {', '.join(f'{l} {t} um' for l, t in r['copper_um'].items())}; vias {r['plating_um']} um; {r['rise_C']} C allowed")
    for net, q in r["nets"].items():
        print(f"\n{net}" + (f": {q['taken']}" if "taken" in q else f": {q['loss_mW']} mW lost; from {q['from']} to " + ", ".join(f"{p} {v} mV" for p, v in q["drop_mV"].items())))
        if q["traces"]:
            t = q["traces"][0]
            print(f"  warmest trace  {t['rise_C']} C  {t['amps']} A, {t['width_mm']} mm on {t['layer']} at ({t['a'][0]}, {t['a'][1]}); {t['needs_mm']} mm needed")
        if q["vias"]:
            t = q["vias"][0]
            print(f"  warmest via    {t['rise_C']} C  {t['amps']} A at ({t['at'][0]}, {t['at'][1]})")
        for l, t in q.get("areas", {}).items():
            print(f"  area on {l}  {t['rise_C']} C  {t['amps']} A through {t['width_mm']} mm at ({t['at'][0]}, {t['at'][1]})")
    print("\n" + ("\n".join([f"OVER THE LIMIT, {len(r['problems'])}:", *("  " + p for p in r["problems"][:40])]) if r["problems"] else "All wide enough for these currents"))


def main():
    a = argparse.ArgumentParser(prog="python -m tools.pcb.currents", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("board")
    a.add_argument("currents")
    a.add_argument("--json")
    a = a.parse_args()
    r = run(a.board, json.loads(Path(a.currents).read_text(encoding="utf-8")))
    show(r)
    if a.json:
        Path(a.json).write_text(json.dumps(r, indent=1) + "\n", encoding="utf-8")
    raise SystemExit(bool(r["problems"]))


if __name__ == "__main__":
    main()
