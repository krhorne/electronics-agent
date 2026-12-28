"""Block diagrams for the report: a few lines of text in REPORT.md become a drawing in REPORT.html.

The text is a small part of Mermaid, which GitHub and VS Code draw by themselves. The page of the report loads nothing from outside, so it is drawn here.

    ```mermaid
    flowchart LR
        plug(["12 V adapter"]) ==> J1["J1<br/>round socket"]
        J1 ==> U1["U1<br/>converter, 4 to 11.5 V"] ==> fan(["Fan"])
        fan -->|pulses| U2["U2<br/>processor"]
        U2 -.->|sets the speed| U1
    ```

`flowchart LR` runs from left to right, `flowchart TB` from top to bottom. A box is on the board, a rounded box `(["..."])` is outside it. The first line of
a label is the name, and `<br/>` begins a line in small print. `==>` is power, `-->` a signal, `-.->` control or data; `<-->` goes both ways. Words on an
arrow stand between bars. Nothing else of Mermaid is read, and a line that cannot be read is a fault, never left out silently.
"""
import html
import math
import re

e = html.escape
KINDS = {"=": "power", "-": "signal", ".": "control or data"}
CLASS = {"power": "power", "signal": "signal", "control or data": "control"}
PAGE = 1150                                                                    # width in the report that a drawing can fill
MORE = {"BT", "BZ", "FB", "IC", "T", "X"}                                  # letters of parts that the report's own list lacks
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
    out = [""]
    for word in line.split():
        if out[-1] and len(out[-1]) + 1 + len(word) > most:
            out.append(word)
        else:
            out[-1] = f"{out[-1]} {word}".strip()
    return out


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


def straight(names, gaps, ties):
    """A place for each name, so that the arrows go sideways as little as possible in all: most of them become straight.

    gaps: (a, b, distance) puts b at least that far behind a. ties: (a, b, offset, weight) wants b = a + offset, at a cost of weight for each unit it is
    off. This is the dual of a flow: a gap carries any amount, a tie at most its weight. The flow is made better along loops until none is left; the
    lengths of the shortest ways in what remains are then the best places.
    """
    ways = [w for a, b, d in gaps for w in ([a, b, -d, 10 ** 9], [b, a, d, 0])]    # each way and, next to it, the way back
    for a, b, offset, weight in ties:
        ways += [[a, b, -offset, weight], [b, a, offset, weight]]
    while True:
        far, came = dict.fromkeys(names, 0), {}
        for _ in range(len(names) + 1):
            last = None
            for n, (a, b, cost, room) in enumerate(ways):
                if room and far[a] + cost < far[b]:
                    far[b], came[b], last = far[a] + cost, n, b
            if last is None:
                return {i: -v for i, v in far.items()}
        for _ in names:                                                        # still shorter after so many turns: there is a loop
            last = ways[came[last]][0]
        loop, i = [], last
        while not loop or i != last:
            loop.append(came[i])
            i = ways[came[i]][0]
        amount = min(ways[n][3] for n in loop)
        for n in loop:
            ways[n][3] -= amount
            ways[n ^ 1][3] += amount


def layout(plan, across):
    """The drawing with a place for everything: boxes and labels as (x, y, w, h), and each arrow as pieces of a curve."""
    boxes, arrows = plan["boxes"], plan["arrows"]
    along, side = (0, 1) if across else (1, 0)                                 # which of x and y runs with the arrows
    layer, back = layers(list(boxes), arrows)
    ends = {i: [0, 0] for i in boxes}
    for k, a in enumerate(arrows):
        ends[a[0]][0 if back[k] else 1] += 1
        ends[a[1]][1 if back[k] else 0] += 1
    text, size = {}, {}
    for i, b in boxes.items():
        text[i] = [(l, NAME) for l in wrap(b["lines"][0], 24)] + [(l, SMALL) for line in b["lines"][1:] for l in wrap(line, 28)]
        w, h = max(width(l, s[0]) * (1.06 if s is NAME else 1) for l, s in text[i]) + 28, sum(s[1] for _, s in text[i]) + 20
        room = max(ends[i]) * 20 + 8
        size[i] = (max(w, 84), max(h, room)) if across else (max(w, 84, room), h)
    # The words of an arrow have a layer of their own, between those of the boxes: so nothing can cover them.
    first_last = [(a[1], a[0]) if back[k] else (a[0], a[1]) for k, a in enumerate(arrows)]
    words = {k: wrap(a[4], 18) for k, a in enumerate(arrows) if a[4]}
    spoken = sorted({layer[first_last[k][0]] for k in words})
    layer = {i: l + sum(s < l for s in spoken) for i, l in layer.items()}
    extra = {s + n + 1 for n, s in enumerate(spoken)}                          # these layers hold words
    rows, chains = [[] for _ in range(max(layer.values()) + 1)], []
    for i in boxes:
        rows[layer[i]].append(i)
    for k, (first, last) in enumerate(first_last):
        chain = [first, *((k, l) for l in range(layer[first] + 1, layer[last])), last]
        for n, c in enumerate(chain[1:-1]):
            rows[c[1]].append(c)
            size[c] = (max(width(l, SMALL[0]) for l in words[k]) + 8, len(words[k]) * SMALL[1] + 2) if n == 0 and k in words else (6, 6)
        chains.append(chain)
    rows = ordered(rows, chains)
    index = {i: n for row in rows for n, i in enumerate(row)}
    port = {}                                                                  # where an arrow leaves (k, 1) and reaches (k, 0) its box, from the middle
    for i in boxes:
        for way in (0, 1):
            here = sorted((index[c[1] if way else c[-2]], k) for k, c in enumerate(chains) if c[0 if way else -1] == i)
            step = min(int((size[i][side] - 24) / max(len(here) - 1, 1)), 34)
            for n, (_, k) in enumerate(here):
                port[k, way] = (2 * n - len(here) + 1) * step // 2
    gaps = [(a, b, math.ceil((size[a][side] + size[b][side]) / 2) + (24 if a in boxes and b in boxes else 14)) for row in rows for a, b in zip(row, row[1:])]
    ties = []
    for k, c in enumerate(chains):
        for n, (a, b) in enumerate(zip(c, c[1:])):
            leaves, reaches = port[k, 1] if n == 0 else 0, port[k, 0] if n == len(c) - 2 else 0
            weight = (2 if arrows[k][2] == "power" else 1) * (8 if a not in boxes and b not in boxes else 2 if a not in boxes or b not in boxes else 1)
            ties.append((a, b, leaves - reaches, weight))                      # a supply and a long arrow should run straight above all
    at = straight([i for row in rows for i in row], gaps, ties)
    deep = [max(size[i][along] for i in row) for row in rows]
    level = {i: n for n, row in enumerate(rows) for i in row}
    gaps = [24 if {n, n + 1} & extra else 40 for n in range(len(rows) - 1)]
    ways = [[(at[c[0]] + port[k, 1]), *(at[i] for i in c[1:-1]), at[c[-1]] + port[k, 0]] for k, c in enumerate(chains)]
    for c, way in zip(chains, ways):
        for i, a, b in zip(c, way, way[1:]):
            gaps[level[i]] = max(gaps[level[i]], min(24 + abs(b - a) / 5, 56))  # an arrow that goes far sideways needs room to turn
    start = [sum(deep[:n]) + sum(gaps[:n]) for n in range(len(rows))]
    turned = lambda a, s: (a, s) if across else (s, a)                         # noqa: E731
    place = lambda i, d: (*turned(start[level[i]] + (deep[level[i]] - d) / 2, at[i] - size[i][side] / 2), *turned(d, size[i][side]))  # noqa: E731
    done = {"across": across, "text": text, "words": words, "arrows": [], "boxes": {i: place(i, deep[level[i]]) for i in boxes}, "labels": {k: place(chains[k][1], size[chains[k][1]][along]) for k in words}}
    paths = []
    for c, way in zip(chains, ways):
        paths.append([(start[level[c[0]]] + deep[level[c[0]]], way[0])])
        for i, s in zip(c[1:-1], way[1:-1]):
            paths[-1] += [(start[level[i]], s), (start[level[i]] + deep[level[i]], s)]
        paths[-1].append((start[level[c[-1]]], way[-1]))
    for k, c in enumerate(chains):                                             # one sweep past a layer of words, where nothing stands in the way
        for i in c[1:-1]:
            if level[i] in extra and not (k in words and i == c[1]):
                n = next(n for n, q in enumerate(paths[k]) if q[0] == start[level[i]])
                old, new = paths[k][n - 1:n + 3], [paths[k][n - 1], paths[k][n + 2]]
                hit = any(overlap((x - 5, y - 5, 10, 10), l) for x, y in (turned(*q) for q in points(new)) for l in done["labels"].values())
                others = [points(part) for m, o in enumerate(paths) if m != k and len(part := within(o, old[0][0], old[-1][0])) > 1]
                if not hit and sum(meet(points(new), o) for o in others) <= sum(meet(points(old), o) for o in others):
                    paths[k][n:n + 2] = []
    done["arrows"] = [{"stops": s, "back": b} for s, b in zip(paths, back)]
    every = [*done["boxes"].values(), *done["labels"].values(), *((*turned(*p), 0, 0) for a in done["arrows"] for p in a["stops"])]
    done["x"], done["y"] = min(b[0] for b in every) - 3, min(b[1] for b in every) - 3
    done["width"], done["height"] = max(b[0] + b[2] for b in every) + 3 - done["x"], max(b[1] + b[3] for b in every) + 3 - done["y"]
    return done


def points(stops):
    """Points on the way of an arrow, (along, sideways)."""
    out = [stops[0]]
    for a, b in zip(stops, stops[1:]):
        out += [(a[0] + (b[0] - a[0]) * (1.5 * t * (1 - t) + t ** 3), a[1] + (b[1] - a[1]) * (3 * t * t - 2 * t ** 3)) for t in (n / 16 for n in range(1, 17))]
    return out


def within(stops, low, high):
    """The pieces of an arrow that lie at least partly between two places along the drawing."""
    keep = [n for n, (a, b) in enumerate(zip(stops, stops[1:])) if b[0] > low and a[0] < high]
    return stops[keep[0]:keep[-1] + 2] if keep else []


def meet(one, other):
    """How often two arrows cross."""
    side = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])  # noqa: E731
    return sum(max(a[0], b[0]) > min(c[0], d[0]) and max(c[0], d[0]) > min(a[0], b[0]) and side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0
               for a, b in zip(one, one[1:]) for c, d in zip(other, other[1:]))


def overlap(a, b):
    """The area that two boxes (x, y, w, h) share."""
    return max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


# ---- the drawing ----------------------------------------------------------------------------------------------------------------------------

def said(plan):
    """The diagram in words, for readers who cannot see it."""
    name = lambda i: plan["boxes"][i]["lines"][0]                              # noqa: E731
    return "Block diagram. " + "; ".join(f"{name(a)} {'to and from' if both else 'to'} {name(b)} ({f'{label}, ' if label else ''}{kind})" for a, b, kind, both, label in plan["arrows"]) + "."


def tip(x, y, way, across, size):
    """An arrow head whose point is at x, y; way is 1 along the axis and -1 against it."""
    points = [(0, 0), (-way * size * 1.5, -size * 0.75), (-way * size * 1.5, size * 0.75)]
    return " ".join(f"{x + (a if across else b):.1f},{y + (b if across else a):.1f}" for a, b in points)


def svg(plan):
    """The drawing as SVG for the report. It has the colours of the page, and runs from top to bottom if it would be too wide."""
    d = layout(plan, plan["across"])
    if d["width"] * SMALLEST > PAGE:
        d = min(d, layout(plan, not plan["across"]), key=lambda d: d["width"])
    across, turned = d["across"], lambda a, s: (a, s) if d["across"] else (s, a)
    lines, heads, over = [], [], []
    for (_, _, kind, both, _), arrow in zip(plan["arrows"], d["arrows"]):
        head = 8 if kind == "power" else 6.5
        stops, at_start, at_end = arrow["stops"], both or arrow["back"], both or not arrow["back"]
        for wanted, at, way in ((at_start, stops[0], -1), (at_end, stops[-1], 1)):
            if wanted:
                heads.append(f'<polygon class="{CLASS[kind]}" points="{tip(*turned(*at), way, across, head)}"/>')
        stops = [(stops[0][0] + (head * 1.3 if at_start else 0), stops[0][1]), *stops[1:-1], (stops[-1][0] - (head * 1.3 if at_end else 0), stops[-1][1])]
        path = "M{:.1f} {:.1f}".format(*turned(*stops[0]))
        for n, ((p, s), (q, r)) in enumerate(zip(stops, stops[1:])):
            m = (p + q) / 2
            path += ("L{:.1f} {:.1f}".format(*turned(q, r)) if abs(s - r) < 0.05 else "C{:.1f} {:.1f} {:.1f} {:.1f} {:.1f} {:.1f}".format(*turned(m, s), *turned(m, r), *turned(q, r)))
        lines.append(f'<path class="{CLASS[kind]}" d="{path}"/>')
    for k, (x, y, w, h) in d["labels"].items():
        over.append(f'<rect class="back" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}"/>')
        over += [f'<text class="on" x="{x + w / 2:.1f}" y="{y + 13 + n * SMALL[1]:.1f}">{e(l)}</text>' for n, l in enumerate(d["words"][k])]
    for i, (x, y, w, h) in d["boxes"].items():
        outside, text = plan["boxes"][i]["outside"], d["text"][i]
        over.append(f'<rect class="{"outside" if outside else "box"}" x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{min(h / 2, 22) if outside else 4:.1f}"/>')
        line = y + (h - sum(s[1] for _, s in text)) / 2
        for l, s in text:
            over.append(f'<text{" class=" + chr(34) + "name" + chr(34) if s is NAME else ""} x="{x + w / 2:.1f}" y="{line + s[1] * 0.74:.1f}">{e(l)}</text>')
            line += s[1]
    size = f'viewBox="{d["x"]:.1f} {d["y"]:.1f} {d["width"]:.1f} {d["height"]:.1f}" width="{d["width"]:.0f}" height="{d["height"]:.0f}"'
    return f'<svg class="flow" role="img" aria-label="{e(said(plan))}" {size} style="min-width:{min(d["width"], d["width"] * SMALLEST):.0f}px">{"".join(lines + heads + over)}</svg>'


def figure(text):
    """The drawing with what its lines mean, for REPORT.html."""
    plan = parse(text)
    used = [k for k in KINDS.values() if any(a[2] == k for a in plan["arrows"])]
    keys = [f'<span><svg class="flow" width="34" height="10" aria-hidden="true"><path class="{CLASS[k]}" d="M1 5H33"/></svg>{k}</span>' for k in used]
    if any(b["outside"] for b in plan["boxes"].values()):
        keys.append('<span><svg class="flow" width="34" height="14" aria-hidden="true"><rect class="outside" x="1" y="1" width="32" height="12" rx="6"/></svg>not on the board</span>')
    return f'<figure class="blocks"><div class="wide">{svg(plan)}</div><figcaption>{"".join(keys)}</figcaption></figure>'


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


def faults(body, kinds, sheet=None):
    """What is wrong with the diagrams of a section; with the schematic also whether its parts and the diagram's agree."""
    real = references(sheet) if sheet else set()
    kinds = {*kinds, *MORE, *(re.sub(r"\d", "", p) for p in real)}
    bad, shown, seen = [], set(), [FENCE.sub("", body)]                        # seen: what the reader sees, so not the short names of the boxes
    if re.search(r"^\s*```", seen[0], re.M):
        bad.append("a line of ``` marks has no partner, or stands too far to the right")
    for text in drawings(body):
        try:
            plan = parse(text)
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
