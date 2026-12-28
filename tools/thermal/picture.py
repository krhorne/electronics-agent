"""A picture of a board's temperatures, for the README of the simulation and for the project's report. Needs numpy.

    from tools.thermal.picture import board
    board("planning/thermal-r1/heat.svg", t, x, y, {"U1": (40.8, 17.9)}, "Full speed, room 50 °C")

t[i, j]: °C of the board's surface, i to the right and j up, as in tools.thermal.grid and geometry.copper_raster (a layer of Model.T, or a raster of the board alone).
x, y: the lines between the boxes in mm, one more than there are boxes. The parts are named with their place in mm and the board's temperature there. Give
the chip's own temperature as a third number, `"U1": (40.8, 17.9, 108)`: it is higher, and the color does not show it. For pictures that are compared, give the same `scale=(lowest, highest)`.
"""
import base64
import html
import math
from pathlib import Path
import struct
import zlib

import numpy as np

RAMP = ("#fdeee4", "#fbd3bb", "#f7b28c", "#f08c5a", "#dd6a35", "#bb4e1e", "#8f3812", "#5f2209")       # one hue, light to dark: cool to hot
WIDE = 860                                                                                          # pixels of the longer side


def png(rgb):
    """An image [row, column, 3] of bytes as PNG."""
    h, w, _ = rgb.shape
    chunk = lambda kind, d: struct.pack(">I", len(d)) + kind + d + struct.pack(">I", zlib.crc32(kind + d))  # noqa: E731
    rows = np.concatenate([np.zeros((h, 1), np.uint8), rgb.reshape(h, w * 3)], axis=1)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows.tobytes(), 9)) + chunk(b"IEND", b"")


def colors(share):
    """0 to 1 as colors of the ramp."""
    stops = np.array([[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in RAMP], float)
    at = np.linspace(0, 1, len(RAMP))
    return np.stack([np.interp(share, at, stops[:, n]) for n in range(3)], axis=-1).round().astype(np.uint8)


def steps(low, high):
    """About five round numbers in between."""
    raw = (high - low) / 5
    size = 10 ** math.floor(math.log10(raw))
    size *= next(f for f in (1, 2, 5, 10) if f * size >= raw * 0.999)
    return [round(n * size, 6) for n in range(math.ceil(low / size - 1e-9), math.floor(high / size + 1e-9) + 1)]


def places(points, sizes, w, h):
    """A free place for each label, as near to its point as there is one: [(x, y) of the left upper corner]"""
    taken, out = [(x - 5, y - 5, x + 5, y + 5) for x, y in points], []
    for (x, y), (a, b) in zip(points, sizes):
        best = None
        for far in range(8, 400, 12):
            for turn in range(16):
                dx, dy = math.cos(turn * math.pi / 8), -math.sin(turn * math.pi / 8)
                cx, cy = x + dx * (far + a / 2), y + dy * (far + b / 2)
                box = (cx - a / 2, cy - b / 2, cx + a / 2, cy + b / 2)
                if box[0] < 2 or box[1] < 2 or box[2] > w - 2 or box[3] > h - 2:
                    continue
                if all(box[2] < t[0] or box[0] > t[2] or box[3] < t[1] or box[1] > t[3] for t in taken):
                    best = box
                    break
            if best:
                break
        best = best or (min(x + 8, w - a), min(y, h - b), 0, 0)                                     # no free place at all: better over another one than left out
        taken.append((best[0], best[1], best[0] + a, best[1] + b))
        out.append(best[:2])
    return out


def board(path, t, x, y, parts, title, scale=None):
    t, x, y = (np.asarray(v, float) for v in (t, x, y))
    if t.shape != (len(x) - 1, len(y) - 1):
        raise ValueError(f"{t.shape[0]} x {t.shape[1]} boxes need {t.shape[0] + 1} and {t.shape[1] + 1} lines; got {len(x)} and {len(y)}")
    if not np.isfinite(t).all():
        raise ValueError("a temperature is missing")
    low, high = scale or (float(t.min()), float(t.max()))
    high = max(high, low + 1)
    long, tall = x[-1] - x[0], y[-1] - y[0]
    s = WIDE / max(long, tall)
    w, h = round(long * s), round(tall * s)
    px, py = x[0] + (np.arange(w) + .5) / s, y[-1] - (np.arange(h) + .5) / s                        # the upper row of the image is the highest y
    cx, cy = (x[1:] + x[:-1]) / 2, (y[1:] + y[:-1]) / 2
    across = np.stack([np.interp(px, cx, t[:, j]) for j in range(len(cy))], axis=1)
    fine = np.stack([np.interp(py, cy, across[i]) for i in range(w)], axis=0)
    image = base64.b64encode(png(colors(np.clip((fine.T - low) / (high - low), 0, 1)))).decode()
    names, points = [], []
    for name, (a, b, *value) in parts.items():
        if not (x[0] <= a <= x[-1] and y[0] <= b <= y[-1]):
            raise ValueError(f"{name} at {a}, {b} mm is not on the board")
        i, j = min(np.searchsorted(x, a, "right") - 1, t.shape[0] - 1), min(np.searchsorted(y, b, "right") - 1, t.shape[1] - 1)
        names.append(f"{name} {t[i, j]:.0f} °C" + (f", chip {value[0]:.0f} °C" if value else ""))
        points.append(((a - x[0]) * s, (y[-1] - b) * s))
    sizes = [(len(n) * 8.4 + 8, 20) for n in names]
    top, left = 58, 12
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w + 110} {h + top + 40}" font-family="system-ui, Helvetica, Arial, sans-serif" font-size="15" fill="#191919">',
           f'<rect width="100%" height="100%" fill="#fff"/><text x="{left}" y="24" font-size="18" font-weight="600">{html.escape(title)}</text>',
           f'<text x="{left}" y="45" fill="#5f5f5f">Temperature of the board, calculated, not measured. Hottest place {t.max():.0f} °C, coolest {t.min():.0f} °C</text>',
           f'<g transform="translate({left},{top})"><image width="{w}" height="{h}" href="data:image/png;base64,{image}"/><rect width="{w}" height="{h}" fill="none" stroke="#5f5f5f"/>']
    for name, (a, b), (u, v), (wide, high_) in zip(names, points, places(points, sizes, w, h), sizes):
        near = min(max(a, u), u + wide), min(max(b, v), v + high_)
        out.append(f'<line x1="{a:.1f}" y1="{b:.1f}" x2="{near[0]:.1f}" y2="{near[1]:.1f}" stroke="#191919"/><circle cx="{a:.1f}" cy="{b:.1f}" r="4" fill="#191919" stroke="#fff" stroke-width="1.5"/>'
                   f'<rect x="{u:.1f}" y="{v:.1f}" width="{wide:.1f}" height="{high_}" rx="3" fill="#fff" fill-opacity=".88"/><text x="{u + 4:.1f}" y="{v + 15:.1f}">{html.escape(name)}</text>')
    bar = "".join(f'<stop offset="{n / (len(RAMP) - 1):.3f}" stop-color="{c}"/>' for n, c in enumerate(RAMP))
    out.append(f'<defs><linearGradient id="bar" x1="0" y1="1" x2="0" y2="0">{bar}</linearGradient></defs><rect x="{w + 16}" width="16" height="{h}" fill="url(#bar)" stroke="#5f5f5f" stroke-width=".5"/>')
    for v in steps(low, high):
        q = h * (high - v) / (high - low)
        out.append(f'<line x1="{w + 32}" x2="{w + 37}" y1="{q:.1f}" y2="{q:.1f}" stroke="#5f5f5f"/><text x="{w + 41}" y="{min(max(q + 5, 11), h):.1f}">{v:g} °C</text>')
    out.append(f'</g><text x="{left}" y="{h + top + 24}" fill="#5f5f5f">{long:g} × {tall:g} mm, seen from the top</text></svg>')
    Path(path).write_text("\n".join(out), encoding="utf-8")
    return Path(path)
