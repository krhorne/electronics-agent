"""Hand-routing guide pictures for a routed board's remaining unconnected items (KiCad 10 bundled Python;
read-only; not a fabrication plot).

    "C:/Program Files/KiCad/10.0/bin/python.exe" tools/routing/gap_map.py <board.kicad_pcb> <drc.json> <out_dir>
        [name=x0,y0,x1,y1 ...]

For every unconnected pair in the KiCad DRC report it finds the two copper islands (KiCad's own connectivity) and
the nearest pad / via / track end between them, and writes:
  gaps.json      one record per gap: net, from, to, distance, island sizes, whether an island holds a zone
  overview.png   the whole board with each gap drawn as a numbered magenta line
  <name>.png     a zoomed crop per name=x0,y0,x1,y1 window (board mm), with a 1 mm grid labelled in KiCad's
                 absolute coordinates, pad numbers, and the gaps numbered
"""
import json
import math
from pathlib import Path
import sys

import pcbnew as p
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.kicad_cli import host  # noqa: E402

LAYER_RGB = {"F.Cu": (205, 60, 50), "In2.Cu": (60, 170, 100), "B.Cu": (60, 110, 200)}
GAP_RGB = (230, 0, 160)
mm = p.ToMM


def pt(v):
    return (mm(v.x), mm(v.y))


def seg_dist(q, a, e):
    dx, dy = e[0] - a[0], e[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0 if length2 == 0 else max(0, min(1, ((q[0] - a[0]) * dx + (q[1] - a[1]) * dy) / length2))
    return math.hypot(a[0] + t * dx - q[0], a[1] + t * dy - q[1])


def find_item(board, desc, pos):
    """The board item the DRC report describes: same net (and layer, for tracks), nearest the reported point."""
    q = (pos["x"], pos["y"])
    best = None
    items = list(board.GetTracks()) + [pad for fp in board.GetFootprints() for pad in fp.Pads()]
    for it in items:
        if "[" + it.GetNetname() + "]" not in desc:
            continue
        if isinstance(it, (p.PAD, p.PCB_VIA)):
            d = math.dist(pt(it.GetPosition()), q)
        else:
            if it.GetLayerName() not in desc:
                continue
            d = seg_dist(q, pt(it.GetStart()), pt(it.GetEnd()))
        if best is None or d < best[0]:
            best = (d, it)
    return best[1]


def island_points(conn, item):
    members = [item] + list(conn.GetConnectedItems(item))
    pts = []
    for x in members:
        if isinstance(x, p.PAD):
            pts.append((pt(x.GetPosition()), f"{x.GetParentFootprint().GetReference()} pin {x.GetNumber()}"))
        elif isinstance(x, p.PCB_VIA):
            pts.append((pt(x.GetPosition()), "via"))
        elif isinstance(x, p.PCB_TRACK):
            for v in (x.GetStart(), x.GetEnd()):
                pts.append((pt(v), f"track end ({x.GetLayerName()})"))
    has_zone = any(isinstance(x, p.ZONE) for x in members)
    return members, pts, has_zone


def find_gaps(board, drc):
    board.BuildConnectivity()
    conn = board.GetConnectivity()
    gaps = []
    for n, entry in enumerate(drc["unconnected_items"], 1):
        (da, pa), (db, pb) = [(q["description"], q["pos"]) for q in entry["items"]]
        a, b = find_item(board, da, pa), find_item(board, db, pb)
        ma, pts_a, za = island_points(conn, a)
        mb, pts_b, zb = island_points(conn, b)
        d, qa, qb = min(((math.dist(x[0], y[0]), x, y) for x in pts_a for y in pts_b), key=lambda r: r[0])
        gaps.append({"n": n, "net": a.GetNetname(), "drc_items": [da, db], "distance_mm": round(d, 2),
                     "from": [round(v, 3) for v in qa[0]], "from_what": qa[1],
                     "to": [round(v, 3) for v in qb[0]], "to_what": qb[1],
                     "island_items": [len(ma), len(mb)], "island_has_zone": [za, zb]})
    return gaps


class Canvas:
    def __init__(self, x0, y0, x1, y1, scale, margin=50):
        self.x0, self.y0, self.sc, self.m = x0, y0, scale, margin
        self.img = Image.new("RGB", (int((x1 - x0) * scale) + 2 * margin, int((y1 - y0) * scale) + 2 * margin),
                             (250, 250, 247))
        self.d = ImageDraw.Draw(self.img)
        self.x1, self.y1 = x1, y1

    def xy(self, x, y):
        return (self.m + (x - self.x0) * self.sc, self.m + (y - self.y0) * self.sc)


def font(size):
    return host.font(size)


def draw(board, gaps, window, out, scale, grid, pad_labels):
    x0, y0, x1, y1 = window
    cv = Canvas(x0, y0, x1, y1, scale)
    d, xy = cv.d, cv.xy
    small, mid, big = font(max(10, int(scale * 0.28))), font(14), font(max(16, int(scale * 0.5)))
    if grid:
        for gx in range(math.ceil(x0), math.floor(x1) + 1):
            d.line([xy(gx, y0), xy(gx, y1)], fill=(228, 228, 222), width=1)
        for gy in range(math.ceil(y0), math.floor(y1) + 1):
            d.line([xy(x0, gy), xy(x1, gy)], fill=(228, 228, 222), width=1)
    labels = []
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            bb = pad.GetBoundingBox()
            l, t, r, b = mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())
            if r < x0 or l > x1 or b < y0 or t > y1:
                continue
            d.rectangle([xy(l, t), xy(r, b)], fill=(175, 178, 186), outline=(120, 122, 130))
            if pad_labels and (r - l) * scale > 9:
                labels.append((xy(*pt(pad.GetPosition())), pad.GetNumber()))
    order = {"In2.Cu": 0, "B.Cu": 1, "F.Cu": 2}
    tracks = [t for t in board.GetTracks() if not isinstance(t, p.PCB_VIA) and t.GetLayerName() in order]
    for t in sorted(tracks, key=lambda t: order[t.GetLayerName()]):
        rgb = LAYER_RGB[t.GetLayerName()]
        w = max(1, round(mm(t.GetWidth()) * scale))
        a, e = xy(*pt(t.GetStart())), xy(*pt(t.GetEnd()))
        d.line([a, e], fill=rgb, width=w)
        for c in (a, e):
            d.ellipse([c[0] - w / 2, c[1] - w / 2, c[0] + w / 2, c[1] + w / 2], fill=rgb)
    for v in board.GetTracks():
        if isinstance(v, p.PCB_VIA):
            c = xy(*pt(v.GetPosition()))
            r = mm(v.GetWidth(p.F_Cu)) / 2 * scale
            d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill=(70, 70, 70))
            r = mm(v.GetDrillValue()) / 2 * scale
            d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], fill=(250, 250, 247))
    for c, text in labels:
        d.text(c, text, font=small, fill=(0, 0, 0), anchor="mm", stroke_width=2, stroke_fill=(255, 255, 255))
    for fp in board.GetFootprints():
        bb = fp.GetBoundingBox(False)
        cx, cy = pt(fp.GetPosition())
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            ref = fp.GetReference()
            if pad_labels or ref[0] in "UJK" or ref.startswith("PS"):
                d.text(xy(cx, mm(bb.GetTop()) - 0.15), ref, font=mid if pad_labels else big,
                       fill=(10, 10, 10), anchor="mb", stroke_width=2, stroke_fill=(255, 255, 255))
    for g in gaps:
        a, e = xy(*g["from"]), xy(*g["to"])
        d.line([a, e], fill=GAP_RGB, width=3)
        for c in (a, e):
            d.ellipse([c[0] - 5, c[1] - 5, c[0] + 5, c[1] + 5], outline=GAP_RGB, width=3)
        mx, my = (a[0] + e[0]) / 2, (a[1] + e[1]) / 2
        if x0 <= g["from"][0] <= x1 and y0 <= g["from"][1] <= y1:
            mx, my = (a[0] * 2 + e[0]) / 3, (a[1] * 2 + e[1]) / 3
        r = 13
        d.ellipse([mx - r, my - r, mx + r, my + r], fill=GAP_RGB)
        d.text((mx, my), str(g["n"]), font=font(16), fill="white", anchor="mm")
    bg, (wd, ht) = (250, 250, 247), cv.img.size
    for box in ([0, 0, wd, cv.m], [0, ht - cv.m, wd, ht], [0, 0, cv.m, ht], [wd - cv.m, 0, wd, ht]):
        d.rectangle(box, fill=bg)
    d.rectangle([xy(x0, y0), xy(x1, y1)], outline=(120, 120, 120))
    for gx in range(math.ceil(x0), math.floor(x1) + 1):
        if grid and gx % grid == 0:
            d.text((xy(gx, y0)[0], cv.m - 8), f"{gx}", font=mid, fill=(90, 90, 90), anchor="mb")
    for gy in range(math.ceil(y0), math.floor(y1) + 1):
        if grid and gy % grid == 0:
            d.text((cv.m - 6, xy(x0, gy)[1]), f"{gy}", font=mid, fill=(90, 90, 90), anchor="rm")
    legend = "red F.Cu  |  blue B.Cu  |  green In2.Cu  |  grey pads  |  magenta: missing connection (number = gap)"
    d.text((cv.m, cv.img.height - 18), legend, font=mid, fill=(40, 40, 40))
    cv.img.save(out)


def main(board_path, drc_path, out_dir, *windows):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    board = p.LoadBoard(str(Path(board_path).resolve()))
    gaps = find_gaps(board, json.loads(Path(drc_path).read_text()))
    (out_dir / "gaps.json").write_text(json.dumps(gaps, indent=1), encoding="utf-8")
    bb = board.GetBoardEdgesBoundingBox()
    draw(board, gaps, (mm(bb.GetLeft()), mm(bb.GetTop()), mm(bb.GetRight()), mm(bb.GetBottom())),
         out_dir / "overview.png", 12, 10, False)
    for w in windows:
        name, box = w.split("=")
        draw(board, gaps, tuple(float(v) for v in box.split(",")), out_dir / f"{name}.png", 48, 1, True)
    print(json.dumps([{k: g[k] for k in ("n", "net", "distance_mm", "from_what", "to_what")} for g in gaps]))


if __name__ == "__main__":
    main(*sys.argv[1:])
