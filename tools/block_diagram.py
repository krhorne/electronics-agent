"""Block diagrams for the report: a few lines of text in REPORT.md become a drawing in REPORT.html.

The text is a small part of Mermaid, which GitHub and VS Code draw by themselves. The page of the report loads nothing from outside, so it is drawn here.

    ```mermaid
    flowchart LR
        plug(["12 V adapter"]) ==> J1["J1<br/>round socket"]
        J1 ==> U1["U1<br/>converter, 4 to 11.5 V"] ==> fan(["Fan"])
        fan -->|pulses| U2["U2<br/>processor"]
        U2 -.->|sets the speed| U1
    ```

The report draws it wider than high, whatever the first line says. Without a board it follows the arrows from left to right. With the file of the board, each
box stands where the first part that it names is on the board, and what is outside stands at the edge where its plug is.

A box is on the board, a rounded box `(["..."])` is outside it. The first line of a label is the name, and `<br/>` begins a line in small print. `==>` is power, `-->` a signal, `-.->` control or data; `<-->` goes both ways. Words on an
arrow stand between bars. Nothing else of Mermaid is read, and a line that cannot be read is a fault, never left out silently.
"""
import functools
import heapq
import html
import itertools
import math
import re

e = html.escape
KINDS = {"=": "power", "-": "signal", ".": "control or data"}
CLASS = {"power": "power", "signal": "signal", "control or data": "control"}
PAGE = 1150                                                                    # width in the report that a drawing can fill
MORE = {"BT", "BZ", "FB", "IC", "T", "X"}                                  # letters of parts that the report's own list lacks
G = 10                                                                         # the arrows run on a grid of this size
SMALLEST = 0.85                                                                # a drawing is not shrunk below this share of its size
NAME, SMALL = (14, 18), (12.5, 16)                                             # size and line height of the two kinds of text
FENCE = re.compile(r"^ {0,3}(`{3,})[ \t]*(\w*)[^\n`]*\n(.*?)^ {0,3}\1`*[ \t]*$", re.M | re.S)       # marks, language, text

_ID = r"[A-Za-z_]\w*"
_NODE = re.compile(rf"\s*({_ID})(?:\(\[\s*(?:\"([^\"]*)\"|([^\"\[\](){{}}|<>]*))\s*\]\)|\[\s*(?:\"([^\"]*)\"|([^\"\[\](){{}}|<>]*))\s*\])?")
_ARROW = re.compile(r"\s*(<)?(==+>|--+>|-\.+->)\s*(?:\|\s*(?:\"([^\"]*)\"|([^\"|\[\](){}<>]*))\s*\|)?")


def drawings(text):
    """The Mermaid texts in a piece of Markdown."""
    return [m[3] for m in FENCE.finditer(text) if m[2].lower() == "mermaid"]


def lines_of(label):
    """The lines of a label, without bold marks."""
    return [w for l in re.split(r"<br\s*/?>", re.sub(r"</?b>", "", label)) if (w := " ".join(l.split()))]


def parse(text):
    """{"across": bool, "boxes": {id: {"lines", "outside"}}, "arrows": [(from, to, kind, both ways, label)]}. ValueError says which line is wrong."""
    rows = [(n, l.strip().rstrip(";").strip()) for n, l in enumerate(text.splitlines(), 1)]
    rows = [(n, l) for n, l in rows if l and not l.startswith("%%")]
    first = re.fullmatch(r"(?:flowchart|graph)\s+(LR|TB|TD)", rows[0][1]) if rows else None
    if not first:
        raise ValueError('the first line must be "flowchart LR" (left to right) or "flowchart TB" (top to bottom)')
    boxes, arrows, named = {}, [], set()

    def group(line, at, n):
        """One box, or several with & between them."""
        ids = []
        while True:
            m = _NODE.match(line, at)
            if not m:
                raise ValueError(f"line {n} cannot be read from here: {line[at:].strip()[:40] or 'the end of the line'}")
            id_, at = m[1], m.end()
            if id_ == "end":
                raise ValueError(f'line {n}: "end" cannot be the name of a box; GitHub would not draw it')
            label = next((g for g in m.groups()[1:] if g is not None), None)
            box = boxes.setdefault(id_, {"lines": [id_], "outside": False})
            if label is not None:
                if not lines_of(label):
                    raise ValueError(f"line {n}: the box {id_} has an empty label")
                if id_ in named and box["lines"] != lines_of(label):
                    raise ValueError(f"line {n}: the box {id_} has two different labels")
                named.add(id_)
                box.update(lines=lines_of(label), outside=m[2] is not None or m[3] is not None)
            ids.append(id_)
            more = re.compile(r"\s*&").match(line, at)
            if not more:
                return ids, at
            at = more.end()

    for n, line in rows[1:]:
        if re.match(r"(subgraph|end|direction|classDef|class|style|linkStyle|click)\b(?!\s*[\[(=<-])", line):
            raise ValueError(f'line {n}: "{line.split()[0]}" is not drawn in the report; use boxes and arrows only')
        left, at = group(line, 0, n)
        while line[at:].strip():
            m = _ARROW.match(line, at)
            if not m:
                raise ValueError(f"line {n} cannot be read from here: {line[at:].strip()[:40]} (a label with signs such as ( ) needs quotation marks)")
            right, at = group(line, m.end(), n)
            kind = KINDS["=" if m[2][0] == "=" else "." if "." in m[2] else "-"]
            for a in left:
                for b in right:
                    if a == b:
                        raise ValueError(f"line {n}: the box {a} leads to itself")
                    arrows.append((a, b, kind, bool(m[1]), " ".join(lines_of(m[3] if m[3] is not None else m[4] or ""))))
            left = right
    if not arrows:
        raise ValueError("it has no arrows")
    alone = [b for b in boxes if not any(b in a[:2] for a in arrows)]
    if alone:
        raise ValueError(f"no arrow leads to or from {', '.join(alone)}")
    return {"across": first[1] == "LR", "boxes": boxes, "arrows": arrows}


# ---- where everything goes ------------------------------------------------------------------------------------------------------------------

def width(text, size):
    """About how wide a text is, rather too wide: the reader's font is not known."""
    return size * sum(0.34 if c in "iljtfrI.,:;|!'()[] -" else 0.92 if c in "mwMW@%—" else 0.72 if c.isupper() or ord(c) > 0x2000 else 0.6 for c in text)


def wrap(line, most):
    """Lines of at most so many characters, about equally long."""
    def cut(most):
        out = [""]
        for word in line.split():
            if out[-1] and len(out[-1]) + 1 + len(word) > most:
                out.append(word)
            else:
                out[-1] = f"{out[-1]} {word}".strip()
        return out
    return next(out for m in range(1, most + 1) if len(out := cut(m)) == len(cut(most)))


def layers(ids, arrows):
    """(the layer of each box, for each arrow whether it runs against the direction)"""
    after, seen, active, back = {i: [] for i in ids}, set(), set(), [False] * len(arrows)
    for k, a in enumerate(arrows):
        after[a[0]].append((k, a[1]))
    order = []

    def visit(i):
        seen.add(i)
        active.add(i)
        for k, j in after[i]:
            if j in active:
                back[k] = True
            elif j not in seen:
                visit(j)
        active.discard(i)
        order.append(i)
    reached = {a[1] for a in arrows}
    for i in [i for i in ids if i not in reached] + list(ids):
        if i not in seen:
            visit(i)
    order.reverse()                                                            # now every arrow that is not turned round leads to a later box
    links = [(b, a) if back[k] else (a, b) for k, (a, b, *_) in enumerate(arrows)]
    layer = dict.fromkeys(ids, 0)
    place = {i: n for n, i in enumerate(order)}
    for a, b in sorted(links, key=lambda l: place[l[0]]):
        layer[b] = max(layer[b], layer[a] + 1)
    for i in reversed(order):                                                  # a branch stands next to what it feeds, not at the far end
        out, into = [b for a, b in links if a == i], [a for a, b in links if b == i]
        if out and len(into) <= len(out):
            layer[i] = max(layer[i], min(layer[b] for b in out) - 1)
    low = min(layer.values())
    return {i: l - low for i, l in layer.items()}, back


def crossings(rows, chains):
    at = {i: n for row in rows for n, i in enumerate(row)}
    level = {i: n for n, row in enumerate(rows) for i in row}
    pairs = {}
    for c in chains:
        for a, b in zip(c, c[1:]):
            pairs.setdefault(level[a], []).append((at[a], at[b]))
    return sum((a[0] - b[0]) * (a[1] - b[1]) < 0 for p in pairs.values() for n, a in enumerate(p) for b in p[n + 1:])


def ordered(rows, chains):
    """The boxes of each layer in the order with the fewest crossings found."""
    near = {i: ([], []) for row in rows for i in row}
    for c in chains:
        for a, b in zip(c, c[1:]):
            near[a][1].append(b)
            near[b][0].append(a)
    best, fewest = [list(r) for r in rows], crossings(rows, chains)
    for start in (rows, [r[::-1] for r in rows]):
        now = [list(r) for r in start]
        for turn in range(16):
            side = turn % 2
            for row in (now if side == 0 else now[::-1]):
                at = {i: (n + 0.5) / len(r) for r in now for n, i in enumerate(r)}
                row.sort(key=lambda i: sum(at[j] for j in near[i][side]) / len(near[i][side]) if near[i][side] else at[i])
            for row in now:                                                    # and exchange neighbours where that helps
                at = {i: n for r in now for n, i in enumerate(r)}
                for n in range(len(row) - 1):
                    a, b = row[n], row[n + 1]
                    if sum((at[i] > at[j]) - (at[i] < at[j]) for s in (0, 1) for i in near[a][s] for j in near[b][s]) > 0:
                        row[n], row[n + 1] = b, a
            if (count := crossings(now, chains)) < fewest:
                best, fewest = [list(r) for r in now], count
    return best


def board(file):
    """({part: (x, y, {edge: distance})}, (width, height)) of a KiCad board seen from the front. x and y, the middle of the part's body, are shares of the
    board's width and height; the distances in mm lead from its body to the four edges. ({}, None) if the outline cannot be read."""
    text, bodies, edge = file.read_text(encoding="utf-8", errors="replace"), {}, []
    for block in re.split(r"\n\s*\(footprint ", text)[1:]:
        ref, at = re.search(r'\((?:property "Reference"|fp_text reference) "([^"]+)"', block), re.search(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)", block)
        if ref and at:
            x, y, turn = float(at[1]), float(at[2]), math.radians(float(at[3] or 0))
            marks = [m for shape in re.findall(r"\(fp_(?:line|rect|poly|arc)\b(?:(?!\(fp_|\(pad ).)*", block, re.S) if re.search(r'\(layer "[FB]\.(?:CrtYd|Fab)"\)', shape)
                     for m in re.findall(r"\((?:start|mid|end|xy) (-?[\d.]+) (-?[\d.]+)\)", shape)] or [("0", "0")]
            spots = [(x + float(a) * math.cos(turn) + float(b) * math.sin(turn), y - float(a) * math.sin(turn) + float(b) * math.cos(turn)) for a, b in marks]
            bodies[ref[1]] = [(min(v), max(v)) for v in zip(*spots)]
    for g in re.findall(r"\(gr_(?:line|rect|arc|circle|poly|curve)\b(?:(?!\(gr_|\(footprint ).)*?\(layer \"Edge\.Cuts\"\)", text, re.S):
        edge += [(float(x), float(y)) for x, y in re.findall(r"\((?:start|mid|end|xy) (-?[\d.]+) (-?[\d.]+)\)", g)]
    if not edge:
        return {}, None
    (x0, x1), (y0, y1) = ((min(v), max(v)) for v in zip(*edge))
    if x1 <= x0 or y1 <= y0:
        return {}, None
    share = lambda v: min(max(v, 0.0), 1.0)                                    # noqa: E731
    return {k: (share(((a + b) / 2 - x0) / (x1 - x0)), share(((c + d) / 2 - y0) / (y1 - y0)), {"left": a - x0, "right": x1 - b, "top": c - y0, "bottom": y1 - d})
            for k, ((a, b), (c, d)) in bodies.items()}, (x1 - x0, y1 - y0)


def wanted(plan, parts):
    """Where the boxes should be: ({box on the board: (x, y)}, {box outside: (side, x, y)}, whether that is the place on the board)."""
    inside = [i for i, b in plan["boxes"].items() if not b["outside"]]
    near = {i: [b if a == i else a for a, b, *_ in plan["arrows"] if i in (a, b)] for i in plan["boxes"]}
    at, edges = {}, {}
    for i in inside:                                                           # the first part that a label names decides
        found = [r for r in re.findall(r"[A-Za-z]+\d+", plan["boxes"][i]["lines"][0]) if r in parts]
        if found:
            at[i], edges[i] = parts[found[0]][:2], parts[found[0]][2]
    real = bool(at) and 2 * len(at) >= len(inside)
    if real:
        while rest := [i for i in inside if i not in at]:                      # a box without a place stands between its neighbours
            known = {i: [at[j] for j in near[i] if j in at] for i in rest}
            i = max(rest, key=lambda i: len(known[i]))
            at[i] = tuple(sum(v) / len(v) for v in zip(*known[i])) if known[i] else (0.5, 0.5)
    else:                                                                      # no board yet: along the arrows, from left to right
        layer, back = layers(list(plan["boxes"]), plan["arrows"])
        rows, chains = [[] for _ in range(max(layer.values()) + 1)], []
        for i in plan["boxes"]:
            rows[layer[i]].append(i)
        for k, a in enumerate(plan["arrows"]):
            first, last = (a[1], a[0]) if back[k] else (a[0], a[1])
            chains.append([first, *((k, l) for l in range(layer[first] + 1, layer[last])), last])
            for c in chains[-1][1:-1]:
                rows[c[1]].append(c)
        used = sorted({layer[i] for i in inside})
        for n, row in enumerate(ordered(rows, chains)):
            for m, i in enumerate(row):
                if i in inside:
                    at[i] = (used.index(n) / max(len(used) - 1, 1), (m + 0.5) / len(row))
    out = {}
    for i, b in plan["boxes"].items():
        if b["outside"]:
            j = next((j for j in near[i] if j in at), None)
            x, y = at.get(j, (0.0, 0.5))
            ways = edges.get(j) if real else None
            side = min(ways, key=ways.get) if ways else "left" if x <= 0.5 else "right"
            out[i] = (side, x, y)
            for j in near[i]:                                                  # its plug stands at that edge, with nothing between
                if j in at and at[j] == (x, y):
                    at[j] = {"left": (0.0, y), "right": (1.0, y), "top": (x, 0.0), "bottom": (x, 1.0)}[side]
                    break
    return at, out, real


def cells(at, out, near, across, down):
    """A cell (column, row) for each box, in a grid of that size on the board with a ring for what is outside. Also how far this is from the wanted places."""
    spots = [(c, r) for r in range(1, down + 1) for c in range(1, across + 1)]
    edge = {j for i in out for j in near[i] if j in at}
    share = lambda n, of: (n - 1) / (of - 1) if of > 1 else 0.5                # noqa: E731
    names = sorted(at, key=lambda i: (at[i], str(i)))

    def cost(i, cell, put, but=None):
        x, y = at[i]
        total = (4 if i in edge else 1) * ((share(cell[0], across) - x) ** 2 + (share(cell[1], down) - y) ** 2)
        for j, other in put.items():
            if j not in (i, but):
                for d, e in ((at[j][0] - x, other[0] - cell[0]), (at[j][1] - y, other[1] - cell[1])):
                    if abs(d) > 0.08 and d * e < 0:                            # left of it on the board, but right of it here
                        total += 0.3 * abs(d) + 0.05
                if j in near[i]:
                    total += 0.004 * (abs(other[0] - cell[0]) + abs(other[1] - cell[1]))
        return total
    put = {}
    for i in names:
        put[i] = min((s for s in spots if s not in put.values()), key=lambda s: cost(i, s, put))
    better = True
    while better:
        better = False
        for i in names:
            for s in spots:
                j = next((k for k, v in put.items() if v == s), None)
                if j == i:
                    continue
                new = {**put, i: s, **({j: put[i]} if j is not None else {})}
                whole = lambda put: cost(i, put[i], put) + (cost(j, put[j], put, i) if j is not None else 0)  # noqa: B023, E731    the pair itself only once: so each step makes the sum of all smaller, and it ends
                if whole(new) < whole(put) - 1e-9:
                    put, better = new, True
    off = sum(cost(i, put[i], put) for i in at) / max(len(at), 1)
    room = {"left": down, "bottom": across, "right": down, "top": across}
    group = {side: [i for i in out if out[i][0] == side] for side in room}
    for side, following in (*zip(room, [*room][1:] + ["left"]), ("left", "bottom"), ("bottom", "right"), ("right", "top")):
        while len(group[side]) > room[side]:                                   # no room left at this edge: round the corner
            group[following].append(group[side].pop())
    if any(len(group[side]) > room[side] for side in room):
        return None, math.inf
    for side, here in group.items():                                           # what is outside, beside its plug
        flat = side in ("top", "bottom")
        aims = {i: next((put[j][0 if flat else 1] for j in near[i] if j in put), 1) for i in here}
        here.sort(key=lambda i: (aims[i], out[i][1 if flat else 2]))
        best = min(itertools.combinations(range(1, (across if flat else down) + 1), len(here)), key=lambda c: sum(abs(n - aims[i]) for n, i in zip(c, here)))
        for n, i in zip(best, here):
            put[i] = {"left": (0, n), "right": (across + 1, n), "top": (n, 0), "bottom": (n, down + 1)}[side]
    return put, off


def layout(plan, parts=None):
    """The drawing with a place for everything, wider than high: boxes and labels as (x, y, w, h), arrows as corners, the edge of the board."""
    boxes, arrows = plan["boxes"], plan["arrows"]
    at, out, real = wanted(plan, parts or {})
    near = {i: [b if a == i else a for a, b, *_ in arrows if i in (a, b)] for i in boxes}
    text, need = {}, {}
    for i, b in boxes.items():
        text[i] = [(l, NAME) for l in wrap(b["lines"][0], 14 if b["outside"] else 20)] + [(l, SMALL) for line in b["lines"][1:] for l in wrap(line, 18)]
        need[i] = (max(width(l, s[0]) * (1.06 if s is NAME else 1) for l, s in text[i]) + 20, max(sum(s[1] for _, s in text[i]) + 16, 20 * min(len(near[i]), 4)))
    even = lambda v: math.ceil(v / (2 * G)) * 2 * G                            # noqa: E731
    choices = []
    for across in range(1, 7):
        for down in range(1, 7):
            if at and not len(at) <= across * down <= 3 * len(at) + 4:
                continue
            put, off = cells(at, out, near, across, down)
            if put is None:
                continue
            columns, rows = ({n: even(max(need[i][k] for i in put if put[i][k] == n)) for n in sorted({c[k] for c in put.values()})} for k in (0, 1))
            wide, high = (sum(v.values()) + 5 * G * (len(v) + 1) for v in (columns, rows))
            choices.append((off + 0.00003 * high + max(0, wide / PAGE - 1) * (0.2 if wide * SMALLEST <= PAGE else 2) + max(0, high / wide - 0.62), len(choices), put, columns, rows))
    for _, _, put, columns, rows in sorted(choices, key=lambda c: c[:2])[:6]:
        lanes = {}
        for _ in range(9):
            done, tight = drawn(plan, put, columns, rows, lanes)
            if done:
                return {**done, "text": text, "real": real}
            for lane in tight:
                lanes[lane] = lanes.get(lane, 0) + 2 * G
    raise ValueError("it has too many arrows for one drawing; make it simpler")


def drawn(plan, put, columns, rows, lanes):
    """(the arrows on a grid of G, in the lanes between the boxes; None), or (None, what needs more room): a lane (0 or 1 for columns or rows, the one
    before it), or ("words", an arrow) that others must keep away from."""
    inside = [i for i, b in plan["boxes"].items() if not b["outside"]]
    start, edge = [], []
    for k, sizes in enumerate((columns, rows)):
        low, high = min((put[i][k] for i in inside), default=0), max((put[i][k] for i in inside), default=0)
        place, v, before, line = {}, 0, None, [0, 0]
        for n, s in sizes.items():
            lane = lanes.get((k, before), 0)
            if n == low:                                                       # the edge of the board runs in the lane to what is outside
                line[0] = v + lane + (4 * G if before is not None else 0)
            v += lane + (8 * G if n == low or before == high else 4 * G) if before is not None else 4 * G if n == low else 0
            if before == high:
                line[1] = v - 4 * G
            place[n], v, before = v, v + s, n
        if before == high:
            line[1] = v + 4 * G
        start.append(place)
        edge.append(line)
    box = {i: (start[0][c], start[1][r], columns[c], rows[r]) for i, (c, r) in put.items()}
    rim = (edge[0][0], edge[1][0], edge[0][1] - edge[0][0], edge[1][1] - edge[1][0])
    router = Router(box, rim, {k for what, k in lanes if what == "words"})
    between = lambda k: [(d, min(put[i][d] for i in plan["arrows"][k][:2])) for d in (0, 1) if len({put[i][d] for i in plan["arrows"][k][:2]}) > 1]  # noqa: E731
    for turn in range(3):
        for k in sorted(range(len(plan["arrows"])), key=lambda k: (router.apart(*plan["arrows"][k][:2]), k)):
            router.lift(k)
            if not router.lay(k, *plan["arrows"][k][:2]):
                return None, [(0, n) for n in list(columns)[:-1]] + [(1, n) for n in list(rows)[:-1]]
    words = {k: a[4] for k, a in enumerate(plan["arrows"]) if a[4]}
    labels, upon = {}, set()
    for k in sorted(words, key=lambda k: -len(words[k])):
        for most in (16, 9):
            lines = wrap(words[k], most)
            place = spot(k, max(width(l, SMALL[0]) for l in lines) + 6, len(lines) * SMALL[1] + 2, router.ways, [*box.values(), *labels.values()], rim)
            if place:
                labels[k], words[k] = place[0], lines
                upon |= {k} if place[1] else set()
                break
        else:
            return None, [*between(k), ("words", k)]
    return {"boxes": box, "rim": rim, "arrows": [corners(router.ways[k]) for k in range(len(plan["arrows"]))], "labels": labels, "words": words, "upon": upon}, None


def corners(way):
    """Only the points where a way turns, and its ends."""
    return [q for n, q in enumerate(way) if n in (0, len(way) - 1) or (way[n - 1][0] == q[0]) != (way[n + 1][0] == q[0])]


def spot(k, w, h, ways, taken, rim):
    """(a place for the words of arrow k, whether it is on the arrow): on a long enough straight piece, or else beside one, where nothing else is."""
    x0, y0, x1, y1 = rim[0], rim[1], rim[0] + rim[2], rim[1] + rim[3]
    lines = [(x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)]
    lines += [(*a, *b) for m, way in ways.items() if m != k for c in [corners(way)] for a, b in zip(c, c[1:])]
    lines = [(min(a, c) - 2, min(b, d) - 2, abs(a - c) + 4, abs(b - d) + 4) for a, b, c, d in lines]
    own, tries = corners(ways[k]), []
    for (a, b), (c, d) in zip(own, own[1:]):
        flat, long = b == d, abs(a - c) + abs(b - d)
        for t in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8):
            x, y = a + (c - a) * t, b + (d - b) * t
            room = min(t, 1 - t) * long - (w if flat else h) / 2
            if room >= 14:                                                     # so much of the arrow still shows on both sides
                tries.append((abs(t - 0.5) - long / 2000, x - w / 2, y - h / 2))
            for x, y in ((x - w / 2, y - h - 3), (x - w / 2, y + 4)) if flat else ((x + 4, y - h / 2), (x - w - 4, y - h / 2)):
                if room >= -10:
                    tries.append((1 + abs(t - 0.5) - long / 2000, x, y))
    mine = [(min(a, c) - 2, min(b, d) - 2, abs(a - c) + 4, abs(b - d) + 4) for (a, b), (c, d) in zip(own, own[1:])]
    for rank, x, y in sorted(tries):
        here = (x, y, w, h)
        if not any(overlap(here, o) for o in [*taken, *lines]) and (rank < 1 and sum(overlap(here, m) > 0 for m in mine) == 1 or rank >= 1 and not any(overlap(here, m) for m in mine)):
            return here, rank < 1
    return None


class Router:
    """Ways on a grid of G, one after the other, each the cheapest beside those that lie already. Ways may cross, but never share a piece."""

    def __init__(self, box, rim, wide=()):
        self.wide = wide                                                       # arrows that others keep away from: their words need room
        self.box = {i: tuple(int(round(v / G)) for v in (x, y, x + w, y + h)) for i, (x, y, w, h) in box.items()}
        self.ways, self.used, self.at, self.beside, self.solid, self.close = {}, {}, {}, {}, {}, set()
        for i, (x0, y0, x1, y1) in self.box.items():
            for x in range(x0 - 1, x1 + 2):
                for y in range(y0 - 1, y1 + 2):
                    if x0 <= x <= x1 and y0 <= y <= y1:
                        self.solid[x, y] = i
                    else:
                        self.close.add((x, y))
        x0, y0, x1, y1 = (int(round(v / G)) for v in (rim[0], rim[1], rim[0] + rim[2], rim[1] + rim[3]))
        self.rim = {**{(x, y): 0 for x in range(x0, x1 + 1) for y in (y0, y1)}, **{(x, y): 1 for x in (x0, x1) for y in range(y0, y1 + 1)}}
        self.rim.update({c: 2 for c in ((x0, y0), (x0, y1), (x1, y0), (x1, y1))})
        self.close |= {(x + a, y + b) for x, y in self.rim for a in (-1, 0, 1) for b in (-1, 0, 1)}
        self.most = (max(x1, *(b[2] for b in self.box.values())) + 3, max(y1, *(b[3] for b in self.box.values())) + 3)

    def apart(self, a, b):
        """The distance between two boxes: near ones get their arrows first."""
        a, b = self.box[a], self.box[b]
        return sum(max(0, a[k] - b[k + 2], b[k] - a[k + 2]) for k in (0, 1))

    def lift(self, k):
        """Takes arrow k away, so that it can be laid anew beside the others."""
        self.shadow(k, -1)
        for q, _ in self.used.pop(k, ()):
            self.at[q].pop(k, None)
        self.ways.pop(k, None)

    def shadow(self, k, sign):
        """What it costs others to run beside arrow k: a little next to it, more and farther if its words need room."""
        for q, _ in self.used.get(k, ()):
            if (flat := self.at[q][k]) < 2:
                for far in (1, 2, 3, 4) if k in self.wide else (1,):
                    for s in ((q[0] + far * flat, q[1] + far * (1 - flat)), (q[0] - far * flat, q[1] - far * (1 - flat))):
                        self.beside[s, flat] = self.beside.get((s, flat), 0) + sign * (2 if k in self.wide else 0.6)

    def ports(self, i):
        """The places on the sides of a box where an arrow can stand: (point, way out, cost)."""
        x0, y0, x1, y1 = self.box[i]
        taken = {q for u in self.used.values() for q, end in u if end}
        for n, (low, high) in enumerate(((x0, x1), (y0, y1))):
            for v in range(low + 1, high):
                for q, way in (((v, y0), (0, -1)), ((v, y1), (0, 1))) if n == 0 else (((x0, v), (-1, 0)), ((x1, v), (1, 0))):
                    if not any(abs(q[0] - o[0]) + abs(q[1] - o[1]) < 2 for o in taken):
                        yield q, way, 0.6 * abs(v - (low + high) / 2)

    def lay(self, k, a, b):
        """Finds the cheapest way of arrow k from box a to box b: short, with few corners and few crossings. False if there is none."""
        goal = {q: (way, c) for q, way, c in self.ports(b)}
        x0, y0, x1, y1 = self.box[b]
        left = lambda q: max(0, x0 - q[0], q[0] - x1) + max(0, y0 - q[1], q[1] - y1)  # noqa: E731
        heap, best, came = [], {}, {}
        for q, way, c in self.ports(a):
            heapq.heappush(heap, (c + left(q), c, q, way))
            best[q, way] = c
        while heap:
            _, cost, q, way = heapq.heappop(heap)
            if cost > best[q, way]:
                continue
            if self.solid.get(q) == b:
                path = [(q, way)]
                while path[-1] in came:
                    path.append(came[path[-1]])
                points = [p for p, _ in reversed(path)]
                self.ways[k] = [(x * G, y * G) for x, y in points]
                self.used[k] = [(p, n in (0, len(points) - 1)) for n, p in enumerate(points)]
                for n, p in enumerate(points):
                    before, after = points[max(n - 1, 0)], points[min(n + 1, len(points) - 1)]
                    self.at.setdefault(p, {})[k] = 0 if before[1] == p[1] == after[1] else 1 if before[0] == p[0] == after[0] else 2
                self.shadow(k, 1)
                return True
            for turn in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if turn == (-way[0], -way[1]) or q in self.solid and turn != way:
                    continue
                flat, here = 0 if turn[0] else 1, [*self.at.get(q, {}).values(), *([self.rim[q]] if q in self.rim else [])]
                if turn != way and here:                                       # no corner on another arrow
                    continue
                new = (q[0] + turn[0], q[1] + turn[1])
                if not (0 <= new[0] <= self.most[0] and 0 <= new[1] <= self.most[1]):
                    continue
                if new in self.solid and (new not in goal or goal[new][0] != (-turn[0], -turn[1])):
                    continue
                there = self.at.get(new, {}).values()
                if any(o != 1 - flat for o in there) or self.rim.get(new, 1 - flat) != 1 - flat:
                    continue
                price = cost + 1 + (5 if turn != way else 0) + 7 * len(there) + (4 if new in self.rim else 0) + (0.7 if new in self.close and new not in goal else 0) + (goal[new][1] if new in goal else 0)
                price += self.beside.get((new, flat), 0)
                if k in self.wide:
                    price += 2 * sum(flat in self.at.get((new[0] + turn[1] * far, new[1] + turn[0] * far), {}).values() for far in (-4, -3, -2, -1, 1, 2, 3, 4))
                if price < best.get((new, turn), math.inf) - 1e-9:
                    best[new, turn], came[new, turn] = price, (q, way)
                    heapq.heappush(heap, (price + left(new), price, new, turn))
        return False


def overlap(a, b):
    """The area that two boxes (x, y, w, h) share."""
    return max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


# ---- the drawing ----------------------------------------------------------------------------------------------------------------------------

def said(plan):
    """The diagram in words, for readers who cannot see it."""
    name = lambda i: plan["boxes"][i]["lines"][0]                              # noqa: E731
    return "Block diagram. " + "; ".join(f"{name(a)} {'to and from' if both else 'to'} {name(b)} ({f'{label}, ' if label else ''}{kind})" for a, b, kind, both, label in plan["arrows"]) + "."


def tip(a, b, size):
    """An arrow head whose point is at b, coming from a."""
    x, y = (b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1])
    return " ".join(f"{b[0] - s * x * 1.5 - d * y * 0.75:.1f},{b[1] - s * y * 1.5 - d * x * 0.75:.1f}" for s, d in ((0, 0), (size, size), (size, -size)))


def towards(a, b, far):
    """The point at that distance from a on the way to b."""
    long = abs(a[0] - b[0]) + abs(a[1] - b[1])
    return a[0] + (b[0] - a[0]) * far / long, a[1] + (b[1] - a[1]) * far / long


def svg(plan, d):
    """The drawing as SVG for the report, in the colours of the page."""
    lines, heads, over = [], [], []
    if any(not b["outside"] for b in plan["boxes"].values()):
        lines.append('<rect class="rim" x="{:.0f}" y="{:.0f}" width="{:.0f}" height="{:.0f}" rx="10"/>'.format(*d["rim"]))
    for (_, _, kind, both, _), way in zip(plan["arrows"], d["arrows"]):
        head = 8 if kind == "power" else 6.5
        heads.append(f'<polygon class="{CLASS[kind]}" points="{tip(way[-2], way[-1], head)}"/>')
        if both:
            heads.append(f'<polygon class="{CLASS[kind]}" points="{tip(way[1], way[0], head)}"/>')
        way = [towards(way[0], way[1], head * 1.3) if both else way[0], *way[1:-1], towards(way[-1], way[-2], head * 1.3)]
        path = "M{:.1f} {:.1f}".format(*way[0])
        for a, b, c in zip(way, way[1:], way[2:]):
            r = min(8, (abs(a[0] - b[0]) + abs(a[1] - b[1])) / 2, (abs(c[0] - b[0]) + abs(c[1] - b[1])) / 2)
            path += "L{:.1f} {:.1f}Q{:.1f} {:.1f} {:.1f} {:.1f}".format(*towards(b, a, r), *b, *towards(b, c, r))
        lines.append(f'<path class="{CLASS[kind]}" d="{path}L{way[-1][0]:.1f} {way[-1][1]:.1f}"/>')
    for k, (x, y, w, h) in d["labels"].items():
        if k in d["upon"]:
            over.append(f'<rect class="back" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}"/>')
        over += [f'<text class="on" x="{x + w / 2:.1f}" y="{y + 13 + n * SMALL[1]:.1f}">{e(l)}</text>' for n, l in enumerate(d["words"][k])]
    for i, (x, y, w, h) in d["boxes"].items():
        outside, text = plan["boxes"][i]["outside"], d["text"][i]
        over.append(f'<rect class="{"outside" if outside else "box"}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{min(h / 2, 22) if outside else 4:.1f}"/>')
        line = y + (h - sum(s[1] for _, s in text)) / 2
        for l, s in text:
            over.append(f'<text{" class=" + chr(34) + "name" + chr(34) if s is NAME else ""} x="{x + w / 2:.1f}" y="{line + s[1] * 0.74:.1f}">{e(l)}</text>')
            line += s[1]
    every = [d["rim"], *d["boxes"].values(), *d["labels"].values(), *((*q, 0, 0) for a in d["arrows"] for q in a)]
    x, y = min(b[0] for b in every) - 3, min(b[1] for b in every) - 3
    w, h = max(b[0] + b[2] for b in every) + 3 - x, max(b[1] + b[3] for b in every) + 3 - y
    return f'<svg class="flow" role="img" aria-label="{e(said(plan))}" viewBox="{x:.0f} {y:.0f} {w:.0f} {h:.0f}" width="{w:.0f}" height="{h:.0f}" style="min-width:{w * SMALLEST:.0f}px">{"".join(lines + heads + over)}</svg>'


@functools.lru_cache(maxsize=32)
def arranged(text, file, _):
    """(what the text says, its drawing). Kept, because the check and the page need the same one; the last argument is the time of the file."""
    plan = parse(text)
    return plan, layout(plan, board(file)[0] if file else {})


def figure(text, file=None):
    """The drawing with what its lines mean, for REPORT.html. With the file of the board the boxes stand as their parts do on it."""
    plan, d = arranged(text, file, file.stat().st_mtime_ns if file else None)
    used = [k for k in KINDS.values() if any(a[2] == k for a in plan["arrows"])]
    keys = [f'<span><svg class="flow" width="34" height="10" aria-hidden="true"><path class="{CLASS[k]}" d="M1 5H33"/></svg>{k}</span>' for k in used]
    if any(not b["outside"] for b in plan["boxes"].values()):
        keys.append('<span><svg class="flow" width="34" height="14" aria-hidden="true"><rect class="rim" x="1" y="1" width="32" height="12" rx="3"/></svg>edge of the board</span>')
    if any(b["outside"] for b in plan["boxes"].values()):
        keys.append('<span><svg class="flow" width="34" height="14" aria-hidden="true"><rect class="outside" x="1" y="1" width="32" height="12" rx="6"/></svg>not on the board</span>')
    if d["real"]:
        keys.append("<span>The boxes stand about where their parts are on the board, seen from the front.</span>")
    return f'<figure class="blocks"><div class="wide">{svg(plan, d)}</div><figcaption>{"".join(keys)}</figcaption></figure>'


# ---- the diagram and the schematic ----------------------------------------------------------------------------------------------------------

def references(sheet):
    """The names of the parts in a KiCad schematic and the sheets below it."""
    found, todo, seen = set(), [sheet], set()
    while todo:
        file = todo.pop()
        if file in seen or not file.is_file():
            continue
        seen.add(file)
        text = file.read_text(encoding="utf-8", errors="replace")
        names = re.findall(r'\(reference "([A-Za-z]+\d+)"', text) or re.findall(r'\(property "Reference" "([A-Za-z]+\d+)"', text)
        found.update(names)
        todo += [file.parent / f for f in re.findall(r'\(property "Sheet ?file" "([^"]+)"', text)]
    return found


def named(text, kinds):
    """The parts that a text names, with "R1 to R4" written out. Only the usual letters count, so STM32 and USB2 are no parts."""
    part = rf"(?<![\w-])({'|'.join(sorted(kinds, key=len, reverse=True))})(\d{{1,3}})(?!\w)"
    found = {a + n for a, n in re.findall(part, text)}
    for a, n, b, m in re.findall(rf"{part}\s*(?:to|–|-|…|\.\.\.?)\s*({'|'.join(kinds)})(\d{{1,3}})(?!\w)", text):
        if a == b and int(n) < int(m):
            found.update(f"{a}{i}" for i in range(int(n), int(m) + 1))
    return found


def begins(line, kinds):
    """The parts at the beginning of a line of a label: "U1", "D1, D2", "R1 to R4"."""
    one = rf"(?:{'|'.join(sorted(kinds, key=len, reverse=True))})\d{{1,3}}(?!\w)"
    m = re.match(rf"{one}(?:\s*(?:,|/|\+|&|–|-|\band\b|\bto\b)\s*{one})*", line)
    return named(m[0], kinds) if m else set()


def faults(body, kinds, sheet=None, file=None):
    """What is wrong with the diagrams of a section; with the schematic also whether its parts and the diagram's agree."""
    real = references(sheet) if sheet else set()
    kinds = {*kinds, *MORE, *(re.sub(r"\d", "", p) for p in real)}
    bad, shown, seen = [], set(), [FENCE.sub("", body)]                        # seen: what the reader sees, so not the short names of the boxes
    if re.search(r"^\s*```", seen[0], re.M):
        bad.append("a line of ``` marks has no partner, or stands too far to the right")
    for text in drawings(body):
        try:
            plan, _ = arranged(text, file, file.stat().st_mtime_ns if file else None)
        except ValueError as exc:
            bad.append(f"the block diagram cannot be drawn: {exc}")
            continue
        seen += [" ".join(b["lines"]) for b in plan["boxes"].values()] + [a[4] for a in plan["arrows"]] + [m[3] for m in FENCE.finditer(body) if m[2].lower() != "mermaid"]
        shown |= {p for b in plan["boxes"].values() if not b["outside"] for l in b["lines"] for p in begins(l, kinds)}
    if real and shown and not bad:
        order = lambda names: ", ".join(sorted(names, key=lambda p: (re.sub(r"\d", "", p), int(re.sub(r"\D", "", p)))))  # noqa: E731
        if shown - real:
            bad.append(f"the block diagram shows {order(shown - real)}, which is not in {sheet.name}")
        if lost := {p for p in real if re.fullmatch(r"U\d+", p)} - shown - named("\n".join(seen), kinds):
            bad.append(f"neither the block diagram nor the text names {order(lost)} of {sheet.name}")
    return bad
