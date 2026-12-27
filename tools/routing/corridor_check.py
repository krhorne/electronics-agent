"""Check a routed board against the layout spec's routing intent (KiCad 10 bundled Python; read-only).

    "C:/Program Files/KiCad/10.0/bin/python.exe" tools/routing/corridor_check.py <board.kicad_pcb> <layout-spec.json>

For every track and via on a corridor net (routing_intent.corridor_nets), report any copper that enters a quiet
zone (routing_intent.quiet_zones) on any layer, with the copper's half-width included. Prints JSON; exit code 1 if
any copper intrudes. Independent of the router: it reads the saved board, not the router's proposals.
"""
import json
from pathlib import Path
import sys

import pcbnew as p


def seg_hits_rect(a, b, rect, grow):
    """True if segment a-b, thickened by `grow`, touches the rectangle (Liang-Barsky on the grown rect)."""
    x0, y0, x1, y1 = rect[0] - grow, rect[1] - grow, rect[2] + grow, rect[3] + grow
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for pp, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if pp == 0:
            if q < 0:
                return False
            continue
        t = q / pp
        if pp < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


def main(board_path, spec_path):
    intent = json.loads(Path(spec_path).read_text()).get("routing_intent")
    if not intent:
        raise SystemExit("layout spec has no routing_intent")
    nets, zones = set(intent["corridor_nets"]), intent["quiet_zones"]
    b = p.LoadBoard(str(Path(board_path).resolve()))
    hits, length = [], {n: 0.0 for n in nets}
    for t in b.GetTracks():
        net = t.GetNetname()
        if net not in nets:
            continue
        if isinstance(t, p.PCB_VIA):
            pos = t.GetPosition()
            a = bb = (p.ToMM(pos.x), p.ToMM(pos.y))
            layer = "via"
        else:
            a = (p.ToMM(t.GetStart().x), p.ToMM(t.GetStart().y))
            bb = (p.ToMM(t.GetEnd().x), p.ToMM(t.GetEnd().y))
            layer = t.GetLayerName()
            length[net] += ((a[0] - bb[0]) ** 2 + (a[1] - bb[1]) ** 2) ** 0.5
        # KiCad 10: a via's width is per layer; GetWidth() without a layer raises a debug assert dialog.
        grow = p.ToMM(t.GetWidth(p.F_Cu) if isinstance(t, p.PCB_VIA) else t.GetWidth()) / 2
        for z in zones:
            if seg_hits_rect(a, bb, z["rect"], grow):
                hits.append({"net": net, "layer": layer, "zone": z["name"], "a": a, "b": bb})
    out = {"corridor_nets": sorted(nets), "copper_mm": {k: round(v, 1) for k, v in length.items()},
           "quiet_zone_intrusions": hits, "passed": not hits}
    print(json.dumps(out, indent=1))
    sys.exit(0 if not hits else 1)


if __name__ == "__main__":
    main(*sys.argv[1:3])
