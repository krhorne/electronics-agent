"""Inspection map of a routed board's copper (KiCad 10 bundled Python; read-only; not a fabrication plot).

    "C:/Program Files/KiCad/10.0/bin/python.exe" tools/routing/copper_map.py <board.kicad_pcb> <layout-spec.json> <out.png>

Draws F.Cu, In2.Cu and B.Cu tracks and vias, pads in grey, the isolation band, and (if the spec has a
routing_intent) the quiet zones in green with the corridor nets drawn thick in purple.
"""
import json
from pathlib import Path
import sys

import pcbnew as p
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.kicad_cli import host  # noqa: E402

COLORS = {"F.Cu": (200, 60, 50), "In2.Cu": (40, 150, 90), "B.Cu": (50, 100, 190)}
CORRIDOR = (130, 40, 200)


def main(board_path, spec_path, out):
    spec = json.loads(Path(spec_path).read_text())
    intent = spec.get("routing_intent", {})
    nets = set(intent.get("corridor_nets", []))
    (ox, oy), (w, h) = spec["board"]["origin_mm"], spec["board"]["size_mm"]
    sc, m = 14, 60
    img = Image.new("RGB", (int(w * sc) + 2 * m, int(h * sc) + 2 * m + 60), "white")
    d = ImageDraw.Draw(img)
    font = host.font(22)
    small = host.font(13)

    def xy(x, y):
        return (m + (x - ox) * sc, m + 60 + (y - oy) * sc)

    d.rectangle([xy(ox, oy), xy(ox + w, oy + h)], fill=(250, 250, 247), outline=(90, 90, 90), width=2)
    bx = spec["domains"]["barrier_x"]
    d.rectangle([xy(bx[0], oy), xy(bx[1], oy + h)], fill=(255, 237, 213))
    for z in intent.get("quiet_zones", []):
        x0, y0, x1, y1 = z["rect"]
        d.rectangle([xy(x0, y0), xy(x1, y1)], fill=(236, 252, 203), outline=(132, 204, 22), width=2)
    b = p.LoadBoard(str(Path(board_path).resolve()))
    for fp in b.GetFootprints():
        for pad in fp.Pads():
            bb = pad.GetBoundingBox()
            d.rectangle([xy(p.ToMM(bb.GetLeft()), p.ToMM(bb.GetTop())),
                         xy(p.ToMM(bb.GetRight()), p.ToMM(bb.GetBottom()))], fill=(185, 188, 195))
    later = []
    for t in b.GetTracks():
        corridor = t.GetNetname() in nets
        if isinstance(t, p.PCB_VIA):
            later.append(("via", t, corridor))
            continue
        layer = t.GetLayerName()
        if layer not in COLORS:
            continue
        a = xy(p.ToMM(t.GetStart().x), p.ToMM(t.GetStart().y))
        e = xy(p.ToMM(t.GetEnd().x), p.ToMM(t.GetEnd().y))
        if corridor:
            later.append(("track", (a, e, t), True))
        else:
            d.line([a, e], fill=COLORS[layer], width=max(2, round(p.ToMM(t.GetWidth()) * sc)))
    for kind, obj, corridor in later:
        if kind == "track":
            a, e, t = obj
            d.line([a, e], fill=CORRIDOR, width=max(4, round(p.ToMM(t.GetWidth()) * sc) + 3))
        else:
            c = xy(p.ToMM(obj.GetPosition().x), p.ToMM(obj.GetPosition().y))
            r = 0.3 * sc
            d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill=CORRIDOR if corridor else (60, 60, 60))
            r = 0.15 * sc
            d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill="white")
    for fp in b.GetFootprints():
        ref = fp.GetReference()
        if ref[0] in "UJK" or ref.startswith("PS"):
            pos = fp.GetPosition()
            d.text(xy(p.ToMM(pos.x), p.ToMM(pos.y)), ref, font=font, fill=(20, 20, 20), anchor="mm")
    d.text((m, 15), Path(board_path).parent.parent.name + "  |  red F.Cu, green In2.Cu, blue B.Cu; purple: "
           "SPI/CS/ERROR corridor; light green: quiet zones; orange: isolation band", font=small, fill=(40, 40, 40))
    img.save(out)


if __name__ == "__main__":
    main(*sys.argv[1:4])
