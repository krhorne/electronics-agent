"""Is every supply pin connected to its capacitor by a short track? Measures along the copper, not the straight
distance, counts the vias, and fails the board if the capacitor meant for a pin is reached by a detour.

Reads the saved .kicad_pcb (no pcbnew) and the KiCad netlist XML. For every IC pin typed power_in or power_out on a
net that is not a ground, it builds the copper graph of that net (track segments, arcs as chords through their
midpoint, vias, pads; T-junctions and track ends inside pads or vias), and finds the shortest copper path from the
pin's pad to each capacitor pad on the net: the path with the fewest vias, and the shortest of those (a via-free
direct track is what the check asks for, even where a path through the rails is shorter). Zones are not followed: a
supply that reaches its capacitor only through a pour is reported as "no track path". Every via counts as going
through all layers.

The capacitor "meant for" a pin is the one named in the layout spec (decoupling_check.pins) or, by default, the
capacitor on the net nearest to the pin in a straight line (placement intent). The pin fails if that capacitor:
- has no track path,
- is reached by a path longer than max_ratio * straight + slack_mm (a detour),
- is reached through more than max_vias vias,
- or lies farther than max_straight_mm in a straight line (no local capacitor).
Exceptions in the spec must carry a reason and are listed in the report: "accept" for a capacitor that is known to be
farther away, "exclude" for a pin whose net has no capacitor on purpose, for example behind a series resistor:
  {"decoupling_check": {"pins": {"U2.3": {"exclude": true, "reason": "3 ohm between capacitor and pin, data sheet p. 42"}}}}
A pass says nothing about the capacitor's value or its way to ground.

usage: python -m tools.pcb.decoupling BOARD.kicad_pcb NETLIST.xml OUT.json [--spec layout-spec.json]
"""
import argparse
import heapq
import json
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from tools.schematic.sexpr import parse, child, children
from .layout_verify import transform, pad_box, _at

DEFAULTS = {"max_ratio": 1.5, "slack_mm": 1.0, "max_vias": 0, "max_straight_mm": 8.0,
            "ground_pattern": "GND", "capacitor_prefix": "C", "ic_prefix": "U"}
COPPER = ("F.Cu", *(f"In{i}.Cu" for i in range(1, 31)), "B.Cu")


def _is(ref, prefix):
    """C12 is a capacitor, CN1 is not."""
    return re.match(re.escape(prefix) + r"\d", ref or "") is not None


def _layers(item):
    found = child(item, "layers") if any(isinstance(s, list) and s and s[0] == "layers" for s in item) else None
    names = [str(v) for v in found[1:]] if found else [str(child(item, "layer")[1])]
    out = set()
    for n in names:
        if n in ("*.Cu", "F&B.Cu"):
            out |= set(COPPER)
        elif n in COPPER:
            out.add(n)
    return out


def _net(item, names):
    n = [s for s in item if isinstance(s, list) and s and s[0] == "net"]
    if not n:
        return None
    v = n[0]
    if len(v) > 2:
        return str(v[2])
    return names.get(str(v[1]), str(v[1]))


def board_copper(board_path):
    """Pads (ref, pin, net, centre, box, layers), tracks and vias of a saved board."""
    tree = parse(Path(board_path).read_text(encoding="utf-8-sig"))
    names = {str(n[1]): str(n[2]) for n in children(tree, "net") if len(n) > 2}
    pads, tracks, vias = [], [], []
    for fp in children(tree, "footprint"):
        props = {q[1]: q[2] for q in children(fp, "property")}
        ref = props.get("Reference")
        at = _at(fp)
        for pad in children(fp, "pad"):
            if not pad[1]:
                continue
            local = _at(pad)
            centre = transform(at, local[:2])
            size = [float(v) for v in child(pad, "size")[1:3]]
            pads.append({"ref": ref, "pin": str(pad[1]), "net": _net(pad, names), "centre": centre,
                         "box": pad_box(centre, size, local[2]), "layers": _layers(pad)})
    for seg in children(tree, "segment") + children(tree, "arc"):
        a = [float(v) for v in child(seg, "start")[1:3]]
        b = [float(v) for v in child(seg, "end")[1:3]]
        pts = [a, b]
        if seg[0] == "arc":
            pts = [a, [float(v) for v in child(seg, "mid")[1:3]], b]
        tracks.append({"net": _net(seg, names), "layer": str(child(seg, "layer")[1]), "pts": pts,
                       "width": float(child(seg, "width")[1])})
    for v in children(tree, "via"):
        vias.append({"net": _net(v, names), "at": [float(x) for x in child(v, "at")[1:3]],
                     "r": float(child(v, "size")[1]) / 2})
    return pads, tracks, vias


def _seg_dist(p, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    q = (ax + t * dx, ay + t * dy)
    return math.dist(p, q), t, q


def _in_box(p, box, tol=1e-3):
    return box[0] - tol <= p[0] <= box[2] + tol and box[1] - tol <= p[1] <= box[3] + tol


class NetGraph:
    """Copper graph of one net. Nodes: ("pad", ref, pin), ("pt", layer, x, y), ("via", i, layer).
    Edge weights: (length_mm, vias)."""

    def __init__(self, net, pads, tracks, vias):
        self.adj = {}
        self.pads = [p for p in pads if p["net"] == net]
        segs = []
        for t in tracks:
            if t["net"] != net:
                continue
            for a, b in zip(t["pts"], t["pts"][1:]):
                segs.append({"layer": t["layer"], "a": tuple(a), "b": tuple(b), "w": t["width"]})
        vs = [v for v in vias if v["net"] == net]
        layers = sorted({s["layer"] for s in segs} | {"F.Cu", "B.Cu"})
        # split points on every segment: its ends plus any other segment end that lands on its interior
        splits = {i: {0.0: s["a"], 1.0: s["b"]} for i, s in enumerate(segs)}
        ends = [(i, e) for i, s in enumerate(segs) for e in (s["a"], s["b"])]
        for i, s in enumerate(segs):
            for j, e in ends:
                if j == i or segs[j]["layer"] != s["layer"]:
                    continue
                d, t, q = _seg_dist(e, s["a"], s["b"])
                if d <= max(s["w"], segs[j]["w"]) / 2 + 1e-3 and 1e-6 < t < 1 - 1e-6:
                    splits[i][t] = q
                    self._edge(("pt", s["layer"], *self._k(e)), ("pt", s["layer"], *self._k(q)), math.dist(e, q), 0)
        for i, s in enumerate(segs):
            pts = [splits[i][t] for t in sorted(splits[i])]
            for p, q in zip(pts, pts[1:]):
                self._edge(("pt", s["layer"], *self._k(p)), ("pt", s["layer"], *self._k(q)), math.dist(p, q), 0)
        # coincident ends on one layer (within half the narrower width)
        for x in range(len(ends)):
            for y in range(x + 1, len(ends)):
                (i, e), (j, f) = ends[x], ends[y]
                if segs[i]["layer"] == segs[j]["layer"] and math.dist(e, f) <= min(segs[i]["w"], segs[j]["w"]) / 2:
                    self._edge(("pt", segs[i]["layer"], *self._k(e)), ("pt", segs[j]["layer"], *self._k(f)),
                               math.dist(e, f), 0)
        # vias: one node per layer; changing layer through the barrel counts one via
        for k, v in enumerate(vs):
            for la in layers:
                for lb in layers:
                    if la < lb:
                        self._edge(("via", k, la), ("via", k, lb), 0.0, 1)
            for i, e in ends:
                if math.dist(e, v["at"]) <= v["r"] + 1e-3:
                    self._edge(("pt", segs[i]["layer"], *self._k(e)), ("via", k, segs[i]["layer"]),
                               math.dist(e, v["at"]), 0)
        # pads: track ends inside the pad on one of its layers (pad copper itself has no length)
        for p in self.pads:
            node = ("pad", p["ref"], p["pin"])
            self.adj.setdefault(node, [])
            for i, e in ends:
                if segs[i]["layer"] in p["layers"] and _in_box(e, p["box"]):
                    self._edge(node, ("pt", segs[i]["layer"], *self._k(e)), 0.0, 0)
            for k, v in enumerate(vs):
                if _in_box(v["at"], p["box"]):          # via in pad
                    for la in p["layers"].intersection(layers):
                        self._edge(node, ("via", k, la), 0.0, 0)

    @staticmethod
    def _k(p):
        return (round(p[0], 4), round(p[1], 4))

    def _edge(self, a, b, length, vias):
        self.adj.setdefault(a, []).append((b, length, vias))
        self.adj.setdefault(b, []).append((a, length, vias))

    def shortest(self, src):
        """Fewest vias from src to every node, then the shortest copper length among those paths.
        Returns {node: (length_mm, vias)}."""
        best = {src: (0, 0.0)}
        heap = [(0, 0.0, 0, src)]
        n = 1
        while heap:
            v, d, _, u = heapq.heappop(heap)
            if (v, d) > best.get(u, (math.inf, math.inf)):
                continue
            for w, length, dv in self.adj.get(u, []):
                cand = (v + dv, d + length)
                if cand < best.get(w, (math.inf, math.inf)):
                    best[w] = cand
                    n += 1
                    heapq.heappush(heap, (cand[0], cand[1], n, w))
        return {k: (d, v) for k, (v, d) in best.items()}


def supply_pins(netlist_path, cfg):
    root = ET.parse(netlist_path).getroot()
    out = []
    for net in root.findall("nets/net"):
        name = net.attrib["name"]
        if cfg["ground_pattern"] in name.upper():
            continue
        for node in net.findall("node"):
            ref, kind = node.attrib["ref"], node.attrib.get("pintype", "")
            if _is(ref, cfg["ic_prefix"]) and kind in ("power_in", "power_out"):
                out.append({"ref": ref, "pin": node.attrib["pin"], "net": name, "kind": kind,
                            "function": node.attrib.get("pinfunction", "")})
    return out


def check(board_path, netlist_path, spec=None):
    cfg = {**DEFAULTS, **((spec or {}).get("decoupling_check", {}))}
    per_pin = cfg.get("pins", {})
    pads, tracks, vias = board_copper(board_path)
    graphs, rows, problems = {}, [], []
    pins = supply_pins(netlist_path, cfg)
    if not pins:
        problems.append("no supply pin found in the netlist, so nothing was checked")
    for sp in pins:
        key = f"{sp['ref']}.{sp['pin']}"
        rule = {**{k: cfg[k] for k in ("max_ratio", "slack_mm", "max_vias", "max_straight_mm")}, **per_pin.get(key, {})}
        if rule.get("exclude"):
            if not rule.get("reason"):
                raise ValueError(f"{key}: exclusion needs a reason")
            rows.append({**sp, "pin_key": key, "status": "excluded", "reason": rule["reason"]})
            continue
        g = graphs.get(sp["net"]) or graphs.setdefault(sp["net"], NetGraph(sp["net"], pads, tracks, vias))
        src = next((p for p in g.pads if p["ref"] == sp["ref"] and p["pin"] == sp["pin"]), None)
        if src is None:
            problems.append(f"{key}: pad not found on the board")
            continue
        caps = [p for p in g.pads if _is(p["ref"], cfg["capacitor_prefix"])]
        dist = g.shortest(("pad", src["ref"], src["pin"]))
        found = []
        for c in caps:
            straight = math.dist(src["centre"], c["centre"])
            path = dist.get(("pad", c["ref"], c["pin"]))
            found.append({"cap": f"{c['ref']}.{c['pin']}", "straight_mm": round(straight, 2),
                          "copper_mm": None if path is None else round(path[0], 2),
                          "vias": None if path is None else path[1]})
        row = {**sp, "pin_key": key, "rule": rule}
        if not found:
            row.update(status="fail", why="no capacitor on the net")
            problems.append(f"{key} ({sp['net']}): no capacitor on the net")
            rows.append(row)
            continue
        reached = [f for f in found if f["copper_mm"] is not None]
        row["nearest_by_copper"] = min(reached, key=lambda f: (f["copper_mm"], f["vias"])) if reached else None
        intended = rule.get("cap")
        if intended:
            meant = next((f for f in found if f["cap"].split(".")[0] == intended), None)
            if meant is None:
                raise ValueError(f"{key}: spec names {intended}, which is not on net {sp['net']}")
        else:
            meant = min(found, key=lambda f: f["straight_mm"])
        row["meant"] = meant
        why = []
        if meant["copper_mm"] is None:
            why.append("no track path (zones are not followed)")
        else:
            if meant["copper_mm"] > rule["max_ratio"] * meant["straight_mm"] + rule["slack_mm"]:
                why.append(f"detour: {meant['copper_mm']} mm of copper for {meant['straight_mm']} mm straight")
            if meant["vias"] > rule["max_vias"]:
                why.append(f"{meant['vias']} vias > {rule['max_vias']}")
        if meant["straight_mm"] > rule["max_straight_mm"]:
            why.append(f"no local capacitor: nearest {meant['straight_mm']} mm > {rule['max_straight_mm']} mm")
        if why and rule.get("accept"):
            if not rule.get("reason"):
                raise ValueError(f"{key}: acceptance needs a reason")
            row.update(status="accepted", why="; ".join(why), reason=rule["reason"])
        elif why:
            row.update(status="fail", why="; ".join(why))
            problems.append(f"{key} ({sp['net']}) to {meant['cap']}: " + "; ".join(why))
        else:
            row["status"] = "pass"
        rows.append(row)
    return {"passed": not problems, "problems": problems, "criteria": {k: cfg[k] for k in DEFAULTS},
            "pins": rows, "counts": {s: sum(1 for r in rows if r.get("status") == s)
                                     for s in ("pass", "fail", "accepted", "excluded")}}


def table(report):
    lines = ["| Pin | Net | Capacitor | Straight mm | Copper mm | Vias | Status |", "|---|---|---|---|---|---|---|"]
    for r in sorted(report["pins"], key=lambda r: (r.get("status") != "fail", r["pin_key"])):
        m = r.get("meant") or {}
        lines.append(f"| {r['pin_key']} | {r['net']} | {m.get('cap', '')} | {m.get('straight_mm', '')} | "
                     f"{m.get('copper_mm', 'none')} | {m.get('vias', '')} | {r.get('status')}"
                     f"{': ' + r['why'] if r.get('why') else ''}{' (' + r['reason'] + ')' if r.get('reason') else ''} |")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("board")
    ap.add_argument("netlist")
    ap.add_argument("out")
    ap.add_argument("--spec")
    a = ap.parse_args()
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8")) if a.spec else None
    rep = check(a.board, a.netlist, spec)
    Path(a.out).write_text(json.dumps(rep, indent=1, default=list), encoding="utf-8")
    Path(a.out).with_suffix(".md").write_text(table(rep) + "\n", encoding="utf-8")
    print(json.dumps({"passed": rep["passed"], "counts": rep["counts"]}))
    for p in rep["problems"]:
        print("FAIL", p)
    raise SystemExit(0 if rep["passed"] else 1)


if __name__ == "__main__":
    main()
