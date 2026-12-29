"""A 3D page of a heat simulation: the parts, the case and the moving air. The project's report shows it in the page. Needs numpy.

    from tools.thermal.view import scene, write
    write("planning/thermal-r1/view", "Board r1 in its case", [
        scene("25 °C room", m, {"Regulator U1": (62, 125, "U1"), "Air at the sensor": (41, 60)}, note="Full speed, closed case", shell=("case",)),
        scene("50 °C room", hot, {"Regulator U1": (87, 125, "U1"), "Air at the sensor": (66, 60)}, note="The same in the hottest room", shell=("case",))])

m: a tools.thermal.grid.Model after run(), or anything with its e, T, u, type, name and room, such as a saved result. x to the right, y to the back, z up.
parts: °C and the limit or None, as in the report's table. The third value is the name that the part has in the model, from fill(..., name="U1"); the page writes the
temperature beside it. The color is the average of each box of the model, so a chip's own temperature, which you give, can be higher.
shell: the names of the case. It is drawn open towards the viewer. ground: what everything stands on.
Writes index.html and data.js. It calculates nothing new, and the page loads nothing from outside.
"""
import base64
import json
import math
from pathlib import Path
import shutil
import zlib

import numpy as np

PAGE = Path(__file__).resolve().with_name("view.html")
SLOW, LONG = 1.2, 14                                                                                # mm/s: slower air is left out; seconds that a path is followed each way


def pack(a):
    """Bytes as differences along the last axis, deflated, as text."""
    a = np.ascontiguousarray(a, np.uint8)
    return base64.b64encode(zlib.compress(np.diff(a.astype(np.int16), axis=-1, prepend=0).astype(np.uint8).tobytes(), 9)).decode()


def field(c, v, p):
    """Linear between the middles `c` of the boxes. v is [n, x, y, z], p is [points, 3]."""
    i, w = [], []
    for a in range(3):
        q = np.clip(np.searchsorted(c[a], p[:, a]) - 1, 0, len(c[a]) - 2)
        i.append(q)
        w.append(np.clip((p[:, a] - c[a][q]) / (c[a][q + 1] - c[a][q]), 0, 1))
    out = 0
    for corner in range(8):
        b = [(corner >> a) & 1 for a in range(3)]
        out = out + v[:, i[0] + b[0], i[1] + b[1], i[2] + b[2]] * np.prod([w[a] if b[a] else 1 - w[a] for a in range(3)], axis=0)
    return out


def extent(e, part):
    """The lowest and highest place of these boxes: [[x0, x1], [y0, y1], [z0, z1]]"""
    at = [np.nonzero(part.any(tuple(b for b in range(3) if b != a)))[0] for a in range(3)]
    return [[float(e[a][i[0]]), float(e[a][i[-1] + 1])] for a, i in enumerate(at)]


def paths(e, T, u, air, room, box, window, hull=None):
    """Ways of the air through the settled speeds: [[x, y, z, °C, seconds], ...] each. With a case first those that pass its openings."""
    size, c = max(box[0][1] - box[0][0], box[1][1] - box[1][0]), [(v[1:] + v[:-1]) / 2 for v in e]
    v, rng = np.concatenate([u * 1e3, T[None]]), np.random.default_rng(3)                           # mm/s
    lo, hi = np.array(window).T
    near = [np.clip(np.array([a - .1 * size, b + .1 * size]), l, h) for (a, b), l, h in zip(box, lo, hi)]
    p = np.concatenate([np.stack([rng.uniform(*r, n) for r in where], 1) for where, n in ((box, 260), (near, 200))])
    cell = lambda q: tuple(np.clip(np.searchsorted(e[a], q[:, a]) - 1, 0, len(c[a]) - 1) for a in range(3))  # noqa: E731
    step, ways, seeds = min(max(.006 * size, .3), 2), [[] for _ in p], p
    for sign in (-1, 1):
        p, live, t = seeds.copy(), air[cell(seeds)].copy(), np.zeros(len(seeds))
        for n in range(700):
            now = field(c, v, p)
            speed = np.sqrt((now[:3] ** 2).sum(0))
            live &= (speed > SLOW) & (abs(t) < LONG)
            if not live.any():
                break
            if n % 5 == 0:
                for k in np.nonzero(live)[0]:
                    ways[k].append((t[k], *p[k], now[3, k]))
            h = step / np.maximum(speed, SLOW)
            q = p + sign * (field(c, v, p + sign * (now[:3] * h / 2).T)[:3] * h).T
            live &= air[cell(q)] & (q > lo).all(1) & (q < hi).all(1)
            p[live], t[live] = q[live], (t + sign * h)[live]
    passing, within, outside = [], [], []
    for way in ways:
        way = np.array(sorted(set(way)))
        if len(way) < 6 or max(np.ptp(way[:, 4]), way[:, 4].max() - room) < .5:
            continue
        long = float(np.linalg.norm(np.diff(way[:, 1:4], axis=0), axis=1).sum())
        if long < .15 * size:
            continue
        way = np.column_stack([way[:, 1:], way[:, 0] - way[0, 0]])
        inside = np.all([(way[:, a] > hull[a][0]) & (way[:, a] < hull[a][1]) for a in range(3)], axis=0) if hull else np.zeros(len(way), bool)
        (within if inside.all() else passing if inside.any() else outside).append((long, way))
    best = lambda l, n: [w for _, w in sorted(l, key=lambda q: -q[0])[:n]]  # noqa: E731
    return best(passing, 36) + best(within, 14 if passing else 28) + best(outside, 20 if hull else 80)


def scene(label, m, parts, note="", shell=(), ground=("table",)):
    """One situation of the page, from one calculated model."""
    if not hasattr(m, "T"):
        raise ValueError(f"{label}: run the model first")
    e, T, u, kind, name = [np.asarray(v, float) for v in m.e], np.asarray(m.T, float), np.asarray(m.u, float), np.asarray(m.type), np.asarray(m.name).astype(str)
    if not (T.shape == kind.shape == name.shape == u.shape[1:] == tuple(len(v) - 1 for v in e)):
        raise ValueError(f"{label}: the sizes of the grid, the temperatures and the speeds differ")
    if not (np.isfinite(T).all() and np.isfinite(u).all()):
        raise ValueError(f"{label}: a temperature or a speed is missing")
    solid = kind > 0
    known = set(name[solid]) - {""}
    for n in (*shell, *(p[2] for p in parts.values() if len(p) > 2)):
        if n not in known:
            raise ValueError(f"{label}: nothing in the model is called {n}. It has: {', '.join(sorted(known))}")
    if not parts:
        raise ValueError(f"{label}: name at least one part with its temperature")
    under, case = solid & np.isin(name, ground), solid & np.isin(name, shell)
    if not (solid & ~under).any():
        raise ValueError(f"{label}: there is nothing in the model but air and ground")
    box, hull = extent(e, solid & ~under), extent(e, case) if case.any() else None
    size = max(box[0][1] - box[0][0], box[1][1] - box[1][0])
    side, low = max(.26 * size, 15), min(box[2][0], extent(e, under)[2][1] if under.any() else box[2][0] - .2 * size)
    window = [[box[0][0] - side, box[0][1] + side], [box[1][0] - side, box[1][1] + side], [low - .04 * size, box[2][1] + max(.6 * size, 30)]]
    window = [[max(a, float(v[0])), min(b, float(v[-1]))] for (a, b), v in zip(window, e)]
    cut = [slice(max(np.searchsorted(v, a + 1e-9, "right") - 1, 0), max(np.searchsorted(v, b - 1e-9), 1)) for (a, b), v in zip(window, e)]
    kept, air = tuple(cut), ~solid
    listed = []
    for n, (value, limit, *called) in parts.items():
        spot = None
        if called:
            (x0, x1), (y0, y1), (_, z1) = extent(e, solid & (name == called[0]))
            spot = [round((x0 + x1) / 2, 2), round((y0 + y1) / 2, 2), round(z1, 2)]
        listed.append(dict(name=n, value=round(float(value), 1), limit=None if limit is None else float(limit), at=spot))
    fast = float(np.sqrt((u ** 2).sum(0))[kept][air[kept]].max(initial=0))
    return dict(label=label, note=note, room=float(m.room), edges=[v[s.start:s.stop + 1] for v, s in zip(e, cut)], T=T[kept], name=np.where(solid, np.where(name == "", "Unnamed part", name), "")[kept],
                parts=listed, fastest=fast, box=box, hull=hull, shell=list(shell), ground=list(ground), paths=paths(e, T, u, air, float(m.room), box, window, hull) if fast * 1e3 > SLOW else [])


def write(folder, title, scenes):
    """index.html and data.js in `folder`. Gives the path of index.html, to be linked in the report's row "Heat"."""
    if not scenes:
        raise ValueError("no situation to show")
    names = ["", *sorted({n for s in scenes for n in np.unique(s["name"])} - {""})]
    if len(names) > 255:
        raise ValueError(f"{len(names)} different names in the model; at most 254 can be shown")
    every = [s["T"] for s in scenes] + [w[:, 3] for s in scenes for w in s["paths"]]
    low, high = math.floor(min(float(t.min()) for t in every)), max(float(t.max()) for t in every)
    step = max((high - low) / 254, .01)
    count = lambda t: np.round((t - low) / step)  # noqa: E731
    hottest = max(float(s["T"][s["name"] != ""].max()) for s in scenes)
    cool = 5 * math.floor(min(s["room"] for s in scenes) / 5)
    data = dict(title=title, lo=low, step=step, names=names, range=[cool, max(5 * math.ceil(hottest / 5), cool + 5)], box=[[min(s["box"][a][0] for s in scenes), max(s["box"][a][1] for s in scenes)] for a in range(3)], scenes=[])
    for s in scenes:
        ids = np.searchsorted(names, s["name"])
        data["scenes"].append(dict({k: s[k] for k in ("label", "note", "room", "parts", "hull")}, edges=[[round(float(q), 3) for q in v] for v in s["edges"]], fastest=round(s["fastest"], 3), ids=pack(ids), T=pack(count(s["T"])),
                                   shell=[names.index(n) for n in s["shell"] if n in names], ground=[names.index(n) for n in s["ground"] if n in names],
                                   paths=[np.column_stack([w[:, :3] * 10, count(w[:, 3]), w[:, 4] * 100]).round().astype(int).ravel().tolist() for w in s["paths"]]))
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data.js").write_text("const DATA=" + json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/") + ";\n", encoding="utf-8")
    shutil.copyfile(PAGE, folder / "index.html")
    return folder / "index.html"
