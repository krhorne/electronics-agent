"""A small reader for the Gerber (RS-274X) and Excellon files that KiCad writes, made without KiCad's plotter and without other packages. Standard library only.

read(path) gives [(dark, [ring, ...])]: every drawn item in order as filled rings in nanometres, y upwards. holes(path) gives [(x, y, diameter)] in mm.
It knows apertures C, R, O and macros with the primitives 1, 4, 20 and 21, lines, arcs, flashes, regions and polarity. Anything else stops it with an error."""
import math
import re

NM = 1000000
STEPS = 256


def circle(x, y, d, n=STEPS):
    r = d / 2 * math.sqrt(2 * math.pi / n / math.sin(2 * math.pi / n))      # same area as the true circle
    return [(x + r * math.cos(2 * math.pi * k / n), y + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


def capsule(a, b, d, n=STEPS // 2):
    """A line from a to b with round ends."""
    if math.dist(a, b) < 1e-9:
        return circle(*a, d)
    t, r = math.atan2(b[1] - a[1], b[0] - a[0]), d / 2
    return [(c[0] + r * math.cos(t + s + math.pi * k / n), c[1] + r * math.sin(t + s + math.pi * k / n)) for c, s in ((b, -math.pi / 2), (a, math.pi / 2)) for k in range(n + 1)]


def turned(points, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [(x * c - y * s, x * s + y * c) for x, y in points]


def rectangle(w, h, x=0, y=0):
    return [(x - w / 2, y - h / 2), (x + w / 2, y - h / 2), (x + w / 2, y + h / 2), (x - w / 2, y + h / 2)]


def macro(lines, values):
    rings = []
    for line in lines:
        if line.startswith("0"):
            continue
        out = []
        for term in line.split(","):
            term = re.sub(r"\$(\d+)", lambda m: repr(values[int(m[1]) - 1]), term)
            if not re.fullmatch(r"[-+0-9.e x/()]+", term):
                raise ValueError(f"Macro term {term!r}")
            out.append(eval(term.replace("x", "*"), {"__builtins__": {}}))
        kind, on, *v = out
        if on != 1:
            raise ValueError("Macro that clears")
        if kind == 1:
            rings.append(turned(circle(v[1], v[2], v[0]), v[3] if len(v) > 3 else 0))
        elif kind == 4:
            n = int(v[0])
            p = list(zip(v[1:2 * n + 3:2], v[2:2 * n + 3:2]))
            if p[0] != p[-1]:
                raise ValueError("Macro outline not closed")
            rings.append(turned(p[:-1], v[2 * n + 3]))
        elif kind == 20:
            w, a, b = v[0], v[1:3], v[3:5]
            t = math.dist(a, b)
            if t > 1e-9:
                nx, ny = -(b[1] - a[1]) / t * w / 2, (b[0] - a[0]) / t * w / 2
                rings.append(turned([(a[0] + nx, a[1] + ny), (a[0] - nx, a[1] - ny), (b[0] - nx, b[1] - ny), (b[0] + nx, b[1] + ny)], v[5]))
        elif kind == 21:
            rings.append(turned(rectangle(v[0], v[1], v[2], v[3]), v[4]))
        else:
            raise ValueError(f"Macro primitive {kind}")
    return rings


def arc(a, b, centre, clockwise):
    r, s, e = math.dist(a, centre), math.atan2(a[1] - centre[1], a[0] - centre[0]), math.atan2(b[1] - centre[1], b[0] - centre[0])
    if abs(math.dist(b, centre) - r) > .01:
        raise ValueError("Not an arc")
    turn = ((s - e) if clockwise else (e - s)) % (2 * math.pi) or 2 * math.pi
    n = max(2, math.ceil(turn / math.radians(3)))
    return [a] + [(centre[0] + r * math.cos(s + (-turn if clockwise else turn) * k / n), centre[1] + r * math.sin(s + (-turn if clockwise else turn) * k / n)) for k in range(1, n)] + [b]


def read(path):
    text = open(path, encoding="ascii").read()
    if not text.rstrip().endswith("M02*") or "%MOMM*%" not in text:
        raise ValueError("Not a complete Gerber file in mm")
    scale = 10 ** int(re.search(r"%FSLAX\d(\d)Y\d\d\*%", text)[1])
    macros, tools, items, region = {}, {}, [], None
    dark, tool, mode, at = True, None, "G01", (0.0, 0.0)
    shut = lambda rings: items.append((dark, [[(round(x * NM), round(y * NM)) for x, y in ring] for ring in rings]))  # noqa: E731
    for extended, plain in re.findall(r"%([^%]*)%|([^%*]*)\*", text):
        if extended:
            parts = [p.strip() for p in extended.replace("\n", "").split("*") if p.strip()]
            for i, p in enumerate(parts):
                if p.startswith("AM"):
                    macros[p[2:]] = parts[i + 1:]
                    break
                if p.startswith("ADD"):
                    number, shape, values = re.fullmatch(r"ADD(\d+)([A-Za-z_][\w.$]*),?(.*)", p).groups()
                    v = [float(q) for q in values.split("X")] if values else []
                    if shape == "C" and len(v) == 1:
                        tools[number] = [circle(0, 0, v[0])], v[0]
                    elif shape == "R" and len(v) == 2:
                        tools[number] = [rectangle(*v)], None
                    elif shape == "O" and len(v) == 2:
                        k = (max(v) - min(v)) / 2
                        tools[number] = [capsule((-k, 0), (k, 0), v[1]) if v[0] > v[1] else capsule((0, -k), (0, k), v[0])], None
                    elif shape in macros:
                        tools[number] = macro(macros[shape], v), None
                    else:
                        raise ValueError(p)
                elif p in ("LPD", "LPC"):
                    dark = p == "LPD"
                elif not p.startswith(("TF", "TA", "TD", "TO", "FSLA", "MOMM")):
                    raise ValueError(f"Not understood: %{p}%")
            continue
        p = plain.strip()
        if not p or p.startswith("G04"):
            continue
        if p in ("G01", "G02", "G03"):
            mode = p
        elif p == "G75" or p == "M02":
            pass
        elif p == "G36":
            region = []
        elif p == "G37":
            shut([r for r in region if len(r) > 2])
            region = None
        elif re.fullmatch(r"D[1-9]\d+", p):
            tool = tools[p[1:]]
        elif m := re.fullmatch(r"(?:X(-?\d+))?(?:Y(-?\d+))?(?:I(-?\d+))?(?:J(-?\d+))?D0([123])", p):
            to = (int(m[1]) / scale if m[1] else at[0], int(m[2]) / scale if m[2] else at[1])
            if m[5] == "1":
                way = [at, to] if mode == "G01" else arc(at, to, (at[0] + int(m[3] or 0) / scale, at[1] + int(m[4] or 0) / scale), mode == "G02")
                if region is not None:
                    region[-1] += way[1:]
                elif tool[1] is None:
                    raise ValueError("Line with an aperture that is not round")
                else:
                    for a, b in zip(way, way[1:]):
                        shut([capsule(a, b, tool[1], 32)])
            elif m[5] == "2":
                if region is not None:
                    region.append([to])
            else:
                shut([[(x + to[0], y + to[1]) for x, y in ring] for ring in tool[0]])
            at = to
        else:
            raise ValueError(f"Not understood: {p}")
    return items


def holes(path):
    text = open(path, encoding="ascii").read()
    head, body = text.split("\n%\n", 1)
    if "\nMETRIC" not in head or not body.rstrip().endswith("M30"):
        raise ValueError("Not a complete drill file in mm")
    sizes = {m[0]: float(m[1]) for m in re.findall(r"^T(\d+)C([\d.]+)$", head, re.M)}
    out, size = [], None
    for line in body.split():
        if m := re.fullmatch(r"T(\d+)", line):
            size = sizes.get(m[1])
        elif m := re.fullmatch(r"X(-?[\d.]+)Y(-?[\d.]+)", line):
            out.append((float(m[1]), float(m[2]), size))
        elif line not in ("G90", "G05", "M30"):
            raise ValueError(f"Not understood: {line}")
    return out
