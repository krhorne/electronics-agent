"""Shapes for a thermal model: a closed STL surface as boxes, and the copper of a finished board as a raster. Needs numpy."""
import json
import pathlib
import struct

import numpy as np


def solid(stl, m):
    """The boxes of model `m` whose middle lies inside this closed surface (binary STL, millimetres)."""
    raw = pathlib.Path(stl).read_bytes()
    n = struct.unpack_from("<I", raw, 80)[0]
    if len(raw) != 84 + 50 * n:
        raise ValueError(f"{stl}: not a binary STL file")
    t = np.frombuffer(raw, np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]), n, 84)["v"].astype(float)
    inside = np.zeros(m.shape, bool)
    lo, hi = t.min(axis=1), t.max(axis=1)
    for i, x in enumerate(m.c[0] + 1.3e-4):                    # a little beside the middle, so that no ray runs along an edge
        s = t[(lo[:, 0] <= x) & (hi[:, 0] > x)]
        if not len(s):
            continue
        a, b = s[:, :, 1].min(axis=1), s[:, :, 1].max(axis=1)
        for j, y in enumerate(m.c[1] + 1.7e-4):
            q = s[(a <= y) & (b > y)]
            if not len(q):
                continue
            A, B, C = q[:, 0], q[:, 1], q[:, 2]
            d = (B[:, 1] - C[:, 1]) * (A[:, 0] - C[:, 0]) + (C[:, 0] - B[:, 0]) * (A[:, 1] - C[:, 1])
            ok = abs(d) > 1e-12
            A, B, C, d = A[ok], B[ok], C[ok], d[ok]
            u = ((B[:, 1] - C[:, 1]) * (x - C[:, 0]) + (C[:, 0] - B[:, 0]) * (y - C[:, 1])) / d
            v = ((C[:, 1] - A[:, 1]) * (x - C[:, 0]) + (A[:, 0] - C[:, 0]) * (y - C[:, 1])) / d
            w = 1 - u - v
            k = (u >= 0) & (v >= 0) & (w >= 0)
            z = np.sort(u[k] * A[k, 2] + v[k] * B[k, 2] + w[k] * C[k, 2])
            inside[i, j] = np.searchsorted(z, m.c[2]) % 2
    return inside


def copper_raster(dump, width, length, h=0.25, via_radius=0.3):
    """Copper of a board in squares of `h` mm: [layer, x, y] true or false, and the number of vias in each square.

    `dump`: the JSON of a board's tracks, pads, vias and fills, in mm, which a short script for the board writes with KiCad's Python;
    its origin is the board's upper left corner. The result has y upwards, with the board's lower left corner at 0, 0."""
    copper = json.loads(pathlib.Path(dump).read_text()) if not isinstance(dump, dict) else dump
    layers = 1 + max([t[0] for t in copper["tracks"]] + [f[0] for f in copper["fills"]] + [p[0] for p in copper["pads"]])
    nx, ny = round(width / h), round(length / h)
    x, y = (np.arange(nx) + 0.5) * h, (np.arange(ny) + 0.5) * h
    got = np.zeros((layers, nx, ny), bool)

    def polygon(layer, ring, value=True):
        r = np.asarray(ring, float)
        a, b = r, np.roll(r, -1, axis=0)
        i0, i1 = np.searchsorted(x, [r[:, 0].min(), r[:, 0].max()])
        for i in range(i0, i1):                                  # even-odd, column by column
            cross = (a[:, 0] > x[i]) != (b[:, 0] > x[i])
            p, q = a[cross], b[cross]
            ys = np.sort(p[:, 1] + (x[i] - p[:, 0]) / (q[:, 0] - p[:, 0]) * (q[:, 1] - p[:, 1]))
            got[layer, i, (np.searchsorted(ys, y) % 2).astype(bool)] = value

    def near(layer, a, b, r):
        a, b = np.asarray(a, float), np.asarray(b, float)
        i0, i1 = np.searchsorted(x, [min(a[0], b[0]) - r, max(a[0], b[0]) + r])
        j0, j1 = np.searchsorted(y, [min(a[1], b[1]) - r, max(a[1], b[1]) + r])
        X, Y = np.meshgrid(x[i0:i1], y[j0:j1], indexing="ij")
        d = b - a
        t = np.clip(((X - a[0]) * d[0] + (Y - a[1]) * d[1]) / max(d @ d, 1e-12), 0, 1)
        got[layer, i0:i1, j0:j1] |= (X - a[0] - t * d[0]) ** 2 + (Y - a[1] - t * d[1]) ** 2 < r * r
    for layer, ring, holes in copper["fills"]:
        polygon(layer, ring)
        for hole in holes:
            polygon(layer, hole, False)
    for p in copper["pads"]:
        polygon(p[0], p[1])
    for layer, a, b, w, _ in copper["tracks"]:
        near(layer, a, b, w / 2)
    via = np.zeros((nx, ny), int)
    for (px, py), _ in copper["vias"]:
        for layer in range(layers):
            near(layer, (px, py), (px, py), via_radius)
        via[min(nx - 1, int(px / h)), min(ny - 1, int(py / h))] += 1
    return got[:, :, ::-1], via[:, ::-1]
