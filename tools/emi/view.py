"""A 3D page of a radio noise estimate: the field on a dome around the set-up and the noise current along every cable. The project's report shows it in the page. Needs numpy.

    from tools.emi.view import layout, write
    f = 25e6 * np.arange(2, 41)                                              # Hz, 30 MHz to 1 GHz; about 40 are enough
    hanging = layout("Hanging down", w, f, {"Clock": {"As drawn": I, "With ferrites": I2}, "Converter": {"As drawn": J, "With ferrites": J2}},
                     cables={"USB cable": usb, "12 V cable": supply}, marks={"Board": (0, 0, .8)}, table=(-.4, .4, -.4, .4, .78))
    write("planning/emi-r1/view", "Radio noise of board r1", [hanging, on_the_table], limit="EN 55032 B",
          guesses={"Cautious": {"Clock": volts, "Converter": more}, "Expected": {"Clock": volts / 2, "Converter": less}}, lines=("Clock",))

w: a tools.emi.wires.Wires after ready(), around x = y = 0, over the metal floor of the test site at z = 0: solve it with matrix(f, floor=True).
I: what w.solve() gave, one row for each frequency. With only one remedy the currents can stand there without a dictionary. Every layout needs the same sources and remedies.
cables: any node of each cable, a number from w.wire() or its place in metres. The cable is followed both ways as far as it does not branch; everything else is drawn thin.
guesses: how strong each source is: peak volts (or amperes) at every frequency, if the currents are for 1 V. Without it the currents count as they are, as peak values.
lines: the sources that send only at these frequencies, like a clock. The others are drawn as one curve.
radius: the `around` that the study gave to site.antennas(3, around); without it the farthest end of a wire. The large number on the page is site.strongest() at those places, so it is
the same as in the study. marks, table: names at a place, and a table top (x0, x1, y0, y1, height), in metres, only to look at.
Writes index.html and data.js. The page loads nothing from outside.
"""
import json
import math
from pathlib import Path
import shutil

import numpy as np

from tools.thermal.view import pack
from . import site, wires

PAGE = Path(__file__).resolve().with_name("view.html")
AZ, EL = np.radians(np.arange(0, 360, 6)), np.radians(np.arange(0, 91, 6))
DISTANCE, STEP = 3, .5                                                       # m, as the limits; dB in one byte
MIRROR = np.array([1, 1, -1])
BANDS = (30, 88, 216, 230, 960, 1000)                                        # MHz: where a limit can step
MEANT = {"EN 55032 B": "limit for homes", "EN 55032 A": "limit for industry", "FCC B": "FCC limit for homes", "FCC A": "FCC limit for industry"}


def dome(w, current, f, reach):
    """Effective dBuV/m on the dome [elevation, azimuth]: the stronger of the two directions of a straight antenna, with the floor's reflection."""
    p = np.array([[reach * math.cos(e) * math.cos(a), reach * math.cos(e) * math.sin(a), reach * math.sin(e)] for e in EL for a in AZ])
    m, turn, z = w.moments(current), np.arctan2(p[:, 1], p[:, 0]), p[:, 2] / reach
    e = np.concatenate([wires.field(m, w.mid, q, f) + wires.field(m * -MIRROR, w.mid * MIRROR, q, f) for q in np.array_split(p, 6)])
    side = np.stack([-np.sin(turn), np.cos(turn), 0 * turn], 1)
    up = np.stack([-z * np.cos(turn), -z * np.sin(turn), np.sqrt(np.maximum(1 - z * z, 0))], 1)
    both = np.maximum(*(abs((e * v).sum(axis=1)) for v in (side, up))).reshape(len(EL), len(AZ))
    both[-1] = both[-1].max()                                                # straight up is one point, not sixty: the antenna can be turned
    return site.dbuv(both)


def chain(w, node):
    """The nodes and the segments of the wire through this node, from the end nearer to x = y = 0."""
    at = {}
    for i, s in enumerate(w.segments):
        for k in s:
            at.setdefault(k, []).append(i)
    if node not in at or len(at[node]) > 2:
        raise ValueError("not in the middle of a wire")
    ways = []
    for i in at[node]:
        way, segments, k = [node], [], node
        while True:
            k = sum(w.segments[i]) - k
            way.append(k)
            segments.append(i)
            if len(at[k]) != 2 or k == node:
                break
            i = next(j for j in at[k] if j != i)
        ways.append((way, segments))
        if k == node:                                                        # a ring: once round is all of it
            break
    if len(ways) == 1:
        nodes, segments = ways[0]
    else:
        nodes, segments = ways[0][0][::-1] + ways[1][0][1:], ways[0][1][::-1] + ways[1][1]
    if np.hypot(*w.N[nodes[0]][:2]) > np.hypot(*w.N[nodes[-1]][:2]):
        nodes, segments = nodes[::-1], segments[::-1]
    return nodes, segments


def layout(label, w, frequencies, currents, cables, marks=None, table=None, radius=None):
    """One set-up of the cables, from one solved model."""
    f = np.asarray(frequencies, float)
    if not hasattr(w, "B"):
        raise ValueError(f"{label}: call ready() and solve the model first")
    if f.ndim != 1 or not len(f) or (np.diff(f) <= 0).any() or f[0] < 30e6 or f[-1] > 1e9:
        raise ValueError(f"{label}: the frequencies must rise, from 30 MHz to 1 GHz, in Hz")
    if not currents or not cables:
        raise ValueError(f"{label}: name at least one source and one cable")
    if w.N[:, 2].min() < -1e-6:
        raise ValueError(f"{label}: something lies under the floor, z = 0")
    currents = {s: v if isinstance(v, dict) else {"": v} for s, v in currents.items()}
    ways = {}
    for name, node in cables.items():
        if not isinstance(node, (int, np.integer)):                          # a place: it must be a node already, node() would make a new one without a word
            node = w.index.get(tuple(np.round(np.asarray(node, float), 7)), -1)
        try:
            ways[name] = chain(w, int(node))
        except ValueError as e:
            raise ValueError(f"{label}: {name}: {e}") from None
    used = [i for _, q in ways.values() for i in q]
    if len(set(used)) < len(used):
        raise ValueError(f"{label}: two of the cables are the same wire")
    around = float(np.hypot(w.N[:, 0], w.N[:, 1]).max() if radius is None else radius)
    if around < np.hypot(w.mid[:, 0], w.mid[:, 1]).max() - 1e-6:
        raise ValueError(f"{label}: the wires reach farther out than the radius of {around} m")
    places, reach, fields = site.antennas(DISTANCE, around), DISTANCE + around, {}
    for s, remedies in currents.items():
        for r, rows in remedies.items():
            rows = np.asarray(rows)
            if rows.shape != (len(f), len(w.B)):
                raise ValueError(f"{label}: {s}: {rows.shape} currents, expected one row for each of {len(f)} frequencies with {len(w.B)} values")
            if not np.isfinite(rows).all():
                raise ValueError(f"{label}: {s}: a current is missing")
            along = np.array([np.linalg.norm(w.moments(i), axis=1) / w.L for i in rows])
            fields[s, r] = dict(test=np.array([float(site.dbuv(site.strongest(w, i, q, places))) for i, q in zip(rows, f)]), dome=np.array([dome(w, i, q, reach) for i, q in zip(rows, f)]),
                                cables={n: site.dbuv(along[:, q]) for n, (_, q) in ways.items()})          # dBuA
    used = set(used)
    return dict(label=label, f=f, reach=reach, fields=fields, cables={n: w.N[q].round(4).tolist() for n, (q, _) in ways.items()}, rest=[[*w.a[i].round(4).tolist(), *w.b[i].round(4).tolist()] for i in range(len(w.L)) if i not in used],
                marks=[[n, [float(q) for q in p]] for n, p in (marks or {}).items()], table=None if table is None else [float(q) for q in table])


def write(folder, title, layouts, limit="EN 55032 B", guesses=None, lines=()):
    """index.html and data.js in `folder`. Gives the path of index.html, to be linked in the report's row "Radio noise"."""
    if not layouts:
        raise ValueError("no layout to show")
    f, keys = layouts[0]["f"], list(layouts[0]["fields"])
    for q in layouts:
        if len(q["f"]) != len(f) or (q["f"] != f).any() or set(q["fields"]) != set(keys):
            raise ValueError(f"{q['label']}: other frequencies, sources or remedies than {layouts[0]['label']}")
    sources, remedies = list(dict.fromkeys(s for s, _ in keys)), list(dict.fromkeys(r for _, r in keys))
    if len(keys) != len(sources) * len(remedies):
        raise ValueError("every source needs the same remedies")
    for s in lines:
        if s not in sources:
            raise ValueError(f"lines: there is no source {s}. There are: {', '.join(sources)}")
    strength = {}
    for g, of in (guesses or {"": {s: 1 for s in sources}}).items():
        if set(of) != set(sources):
            raise ValueError(f"{g}: give the strength of every source: {', '.join(sources)}")
        for s, v in of.items():
            v = np.broadcast_to(np.asarray(v, float), f.shape)
            if not (np.isfinite(v).all() and (v > 0).all()):
                raise ValueError(f"{g}: the strength of {s} must be over 0 at every frequency")
            strength.setdefault(s, {})[g] = 20 * np.log10(v)
    allowed = np.array([site.limit(q, limit) for q in f])
    top = max(float((q["fields"][s, r]["dome"].max(axis=(1, 2)) + v - allowed).max()) for q in layouts for s, r in keys for v in strength[s].values())
    low = {k: max(float(v.max()) for q in layouts for x in q["fields"].values() for v in (x["cables"].values() if k == "cables" else [x[k]])) - 254 * STEP for k in ("dome", "cables")}
    bytes_ = lambda v, k: pack(np.clip(np.round((v - low[k]) / STEP), 0, 255))  # noqa: E731
    data = dict(title=title, mhz=[round(float(q) / 1e6, 3) for q in f], limit=allowed.tolist(), meant=MEANT[limit], bands=[[a, b, site.limit((a + b) / 2 * 1e6, limit)] for a, b in zip(BANDS, BANDS[1:])],
                az=len(AZ), el=len(EL), step=STEP, low=low, span=int(np.clip(5 * math.ceil(top / 5), 15, 40)), sources=sources, remedies=remedies, guesses=list(next(iter(strength.values()))), lines=[s in lines for s in sources],
                strength=[[v.round(2).tolist() for v in strength[s].values()] for s in sources],
                layouts=[dict(label=q["label"], reach=round(q["reach"], 3), marks=q["marks"], table=q["table"], rest=q["rest"], names=list(q["cables"]), cables=list(q["cables"].values()),
                              sets=[[dict(test=x["test"].round(2).tolist(), dome=bytes_(x["dome"], "dome"), amps=[bytes_(v, "cables") for v in x["cables"].values()]) for r in remedies for x in [q["fields"][s, r]]] for s in sources]) for q in layouts])
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data.js").write_text("const DATA=" + json.dumps(data, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/") + ";\n", encoding="utf-8")
    shutil.copyfile(PAGE, folder / "index.html")
    return folder / "index.html"
