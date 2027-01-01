"""REPORT.html: the page a person reads to follow a design: its choices, schematic, board and simulation results.

The words come from REPORT.md. Everything else is read when the page is made: the checks behind each step and whether they belong to the board
that is linked now, the margin to each limit, the simulation at its worst corner, and from KiCad the pictures, the board's figures and its parts.
The page is one file that loads nothing from outside. Without KiCad it is made all the same, and says what is missing.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
import hashlib
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import unquote

from . import block_diagram, margins, report

e = html.escape
MARKS = {"done": "✓", "in work": "●", "needs you": "!", "problem": "✕", "not started": "○", "skipped": "–"}
TIGHT = 0.1                                              # a margin under this share is marked as small
BOARD, SCHEMATIC = ".kicad_pcb", ".kicad_sch"
KINDS = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
ABOUT = {"Schematic": SCHEMATIC, "Board checks": BOARD, "Board review": BOARD, "Order files": BOARD}
PART_FIELDS = "Reference,QUANTITY,Value,Footprint,MPN,Manufacturer,DNP"


# ---- numbers and margins -------------------------------------------------------------------------------------------------------------------

PREFIX = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9}
BASE = {"V", "Vrms", "Vpp", "A", "Arms", "App", "W", "Ω", "Hz", "F", "H", "s", "m", "g", "J", "Ah", "Wh", "VA", "bit", "%", "°C", "K", "dB", "ppm", "°C/W", "K/W", "V/V", "V/√Hz", "°"}
PLAIN = {"%", "°C", "K", "dB", "ppm", "bit", "°C/W", "K/W", "°", ""}                          # never written with a prefix such as milli
NUM = r"(?<![\w.,])([-−+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?![\d]|[.,]\d)"
UNIT = r"\s*([%°µμΩA-Za-z][\w°µμΩ/√]*|%)"
RANGE = re.compile(NUM + rf"(?:{UNIT})?\s*(?:to|–|…|\.\.\.)\s*([-−+]?\d+(?:\.\d+)?){UNIT}")
AROUND = re.compile(NUM + rf"(?:{UNIT})?\s*(?:±|\+/-)\s*(\d+(?:\.\d+)?){UNIT}")
ONE = re.compile(NUM + UNIT)
MOST = r"at most|no more than|not more than|not above|less than|below|under|maximum|max\.?|≤|<=|<"
LEAST = r"at least|no less than|not less than|not below|not under|more than|above|minimum|min\.?|≥|>=|>"
LIMIT = re.compile(rf"(?:(?P<most>{MOST})|(?P<least>{LEAST}))\s*(?:of\s*)?(?P<q>{ONE.pattern})", re.I)
LIMIT_AFTER = re.compile(rf"(?P<q>{ONE.pattern})\s*(?:(?P<most>maximum|max\b)|(?P<least>minimum|min\b))", re.I)


def number(text):
    return float(text.replace("−", "-").replace(",", ""))


def unit(token):
    """(factor, base unit) of `mA`, `kΩ`, `°C`; None if it is not a unit."""
    token = re.sub(r"[Oo]hms?$", "Ω", token or "")
    if token in BASE:
        return 1.0, token
    if token[:1] in PREFIX and token[1:] in BASE - PLAIN:
        return PREFIX[token[0]], token[1:]
    return None


def quantities(text):
    """Every number with a unit in a cell, as (value in the base unit, base unit). `4.9 to 5.1 V` gives both ends."""
    found, rest = [], text
    for pattern in (RANGE, AROUND):
        for m in pattern.finditer(rest):
            u, first = unit(m[4]), unit(m[2]) if m[2] else None
            if not u or (m[2] and not first):
                continue
            a, b = number(m[1]) * (first or u)[0], number(m[3]) * u[0]
            if pattern is AROUND:
                base = (first or u)[1]
                if u[1] == "%" and base != "%":
                    b = abs(a) * number(m[3]) / 100
                a, b = a - b, a + b
                found += [(a, base), (b, base)]
            else:
                found += [(a, (first or u)[1]), (b, u[1])]
            rest = rest.replace(m[0], " ; ", 1)
    for m in ONE.finditer(rest):
        u = unit(m[2])
        if u:
            found.append((number(m[1]) * u[0], u[1]))
    return found


def limits(needed):
    """(least, most, unit) of a cell "Needed"; None if no limit can be read in it."""
    low = high = base = None
    for pattern in (LIMIT, LIMIT_AFTER):
        for m in pattern.finditer(needed):
            got = quantities(m["q"])
            if not got or (base and got[0][1] != base):
                continue
            value, base = got[0]
            if m["most"]:
                high = value if high is None else min(high, value)
            else:
                low = value if low is None else max(low, value)
        if base:
            return low, high, base
    if RANGE.search(needed) or AROUND.search(needed):
        got = quantities((RANGE.search(needed) or AROUND.search(needed))[0])
        if len(got) == 2 and got[0][1] == got[1][1]:
            return min(got[0][0], got[1][0]), max(got[0][0], got[1][0]), got[0][1]
    return None


def left(limit, values):
    """(distance of the worst value to its limit, that distance as a share). Negative: over the limit. The share is of the limit itself; of half the width
    if there are two limits; None for temperatures and other scales on which a share means nothing."""
    low, high, base = limit
    room = min([high - v for v in values if high is not None] + [v - low for v in values if low is not None])
    whole = (high - low) / 2 if low is not None and high is not None else abs(high if high is not None else low)
    return room, room / whole if whole and base not in ("°C", "K", "dB", "°") else None


def show(value, base):
    if base in PLAIN or base.startswith("dB") or value == 0:
        return f"{value:.3g}{'' if base == '°' else ' '}{base}".strip()
    for factor, prefix in ((1, ""), (1e-3, "m"), (1e-6, "µ")) if base == "V/V" else ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1, ""), (1e-3, "m"), (1e-6, "µ"), (1e-9, "n"), (1e-12, "p")):
        if abs(value) >= factor * 0.9999:
            break
    digits = value / factor
    return f"{digits:.0f} {prefix}{base}" if abs(digits) >= 100 else f"{digits:.3g} {prefix}{base}"


def margin(row):
    """(class, words) for a row of "Numbers". A measured value counts before a simulated one, that before a calculated one."""
    limit = limits(row[1])
    if not limit:
        return "none", "no limit to compare with"
    for basis, cell in (("measured", row[4]), ("simulated", row[3]), ("calculated", row[2])):
        values = [v for v, base in quantities(cell) if base == limit[2]]
        if values:
            room, share = left(limit, values)
            part = f" ({abs(share):.0%})" if share is not None else ""
            if room < 0:
                return "bad", f"{show(-room, limit[2])} over the limit{part}, {basis}"
            return "tight" if share is not None and share < TIGHT else "good", f"{show(room, limit[2])} left{part}, {basis}"
    return "none", "no value to compare yet"


def over(row):
    """The columns of a row of "Numbers" whose value breaks the limit."""
    limit = limits(row[1])
    if not limit:
        return []
    bad = []
    for name, cell in zip(("calculated", "simulated", "measured"), row[2:5]):
        values = [v for v, base in quantities(cell) if base == limit[2]]
        if values and left(limit, values)[0] < -1e-9 * max(map(abs, values)):
            bad.append(name)
    return bad


# ---- what the evidence says -----------------------------------------------------------------------------------------------------------------

def load(file):
    try:
        return json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def recorded(data, suffix):
    """The SHA-256 of every file with this suffix that a tool's report names."""
    if isinstance(data, dict):
        if isinstance(data.get("sha256"), str) and str(data.get("path", "")).lower().endswith(suffix):
            yield data["sha256"].lower()
        for v in data.values():
            yield from recorded(v, suffix)
    elif isinstance(data, list):
        for v in data:
            yield from recorded(v, suffix)


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def current(steps, folder):
    """The board and the schematic that REPORT.md links in the steps of those names: {suffix: file}."""
    found = {}
    for step, suffix in (("Schematic", SCHEMATIC), ("Board", BOARD)):
        for r in steps:
            if r[0] == step:
                for l in report.links(r[3]):
                    file = folder / unquote(l)
                    if file.suffix == suffix and file.is_file():
                        found.setdefault(suffix, file)
    return found


def stale(data, suffix, file):
    """Does this evidence name files of this kind, but not the one that is linked now?"""
    known = set(recorded(data, suffix))
    return bool(known) and sha(file) not in known


def facts(file, now, about=None):
    """What a tool's report says itself: [(class, words)]. `about`: the kind of file it must have been made for; another one is only named if it fits."""
    data = load(file)
    if not isinstance(data, dict):
        return [("bad", "cannot be read")] if data is None else []
    out = []
    if isinstance(data.get("passed"), bool):
        out.append(("good", "passed") if data["passed"] else ("bad", "did not pass"))
    lists = {"violations": data.get("violations"), "unconnected": data.get("unconnected_items"), "differences to the schematic": data.get("schematic_parity")}
    if isinstance(data.get("sheets"), list):
        lists["violations"] = [v for s in data["sheets"] if isinstance(s, dict) for v in s.get("violations", [])]
    for name, items in lists.items():
        if isinstance(items, list):
            count = {}
            for item in items:
                count[item.get("severity", "finding")] = count.get(item.get("severity", "finding"), 0) + 1
            out.append(("bad" if set(count) - {"warning", "exclusion"} else "tight" if count else "good",
                        f"{name}: " + (", ".join(f"{n} {s}" + "s" * (n > 1) for s, n in sorted(count.items())) or "0")))
    if data.get("type") == "margins" and not margins.faults(data):
        rooms = [r for r in map(margins.room, data["rows"]) if r is not None]
        if rooms:
            out.append(("bad" if min(rooms) < 0 else "good", f"{sum(r >= 0 for r in rooms)} of {len(rooms)} within limits"))
    if isinstance(data.get("measures"), dict):
        limited = [m for m in data["measures"].values() if m.get("bounds") or m.get("errors")]
        good = sum(bool(m.get("passed")) for m in limited)
        out.append(("good" if good == len(limited) else "bad", f"{good} of {len(limited)} values within limits at {len(data.get('corners', {}))} corners") if limited else ("none", "no limit was given"))
    for suffix, name in ((BOARD, "board"), (SCHEMATIC, "schematic")):
        if suffix in now and any(recorded(data, suffix)):
            old = stale(data, suffix, now[suffix])
            if old and suffix != about:
                continue
            out.append(("bad", f"made for another {name} file") if old else ("good", f"made for the {name} linked here"))
    if out and about in now and not any("made for" in words for _, words in out):
        out.append(("none", "does not record which file it was made for"))
    return out


def problems(text, folder):
    """What `check` can only find by reading the numbers and the evidence. For pages whose form is right."""
    parts = {name: report.rows(body)[1] for name, body in report.sections(text).items()}
    bad, known = [], " ".join(report.sections(text)[k] for k in ("Risks", "Needs you")).lower()
    for r in parts["Numbers"]:
        if r[0].lower() in known:                                                               # shown in red all the same, but the user has been told
            continue
        bad += [f"Numbers: {r[0]}: the {name} value breaks the limit \"{r[1]}\" (tell the user by naming \"{r[0]}\" under Risks or Needs you; the cell must hold values of this requirement only)" for name in over(r)]
    for name, (state, _, evidence) in report.estimates(text).items():
        for l, data in tables(evidence, folder) if state == "done" else []:
            wrong = margins.faults(data)
            bad += [f"{report.HEAT}: {l}: {w}" for w in wrong]
            bad += [f"{report.HEAT}: {r['name']} goes over its limit in {l} (tell the user by naming \"{r['name']}\" under Risks or Needs you)"
                    for r in ([] if wrong else data["rows"]) if (margins.room(r) or 0) < 0 and r["name"].lower() not in known]
    now = current(parts["Steps"], folder)
    bad += [f"{step}: {report.state(cell)}, but this page cannot show it: link its {suffix} file in the column Evidence" + (" (it is linked in another column)" if suffix in result else "")
            for step, cell, result, _ in parts["Steps"] for suffix in [{"Schematic": SCHEMATIC, "Board": BOARD}.get(step)] if suffix and suffix not in now and report.state(cell) in ("done", "needs you")]
    for name, body in report.sections(text).items():
        files = (now.get(SCHEMATIC), now.get(BOARD)) if name == "How it works" else ()
        bad += [f"{name}: {w}" for w in block_diagram.faults(body, PARTS, *files)]
    for step, cell, _, evidence in parts["Steps"]:
        suffix = ABOUT.get(step)
        if suffix in now and report.state(cell) == "done":
            for l in report.links(evidence):
                file = folder / unquote(l)
                if file.suffix == ".json" and file.is_file() and stale(load(file), suffix, now[suffix]):
                    bad.append(f"{step}: done, but {l} was made for another file than {now[suffix].name} as it is now")
    return bad


# ---- from KiCad -----------------------------------------------------------------------------------------------------------------------------

def uri(file):
    kind = KINDS[file.suffix.lower()]
    return f"data:{kind};base64,{base64.b64encode(file.read_bytes()).decode()}"


def crop(file):
    """Cuts an exported sheet down to what is drawn on it: a small circuit on a large sheet could not be read otherwise."""
    text = file.read_text(encoding="utf-8")
    points = [(float(x), float(y)) for d in re.findall(r'<path[^>]*? d="([^"]+)"', text) for x, y in re.findall(r"[ML]\s*(-?[\d.]+)[ ,]+(-?[\d.]+)", d)]
    points += [(float(x), float(y)) for x, y in re.findall(r'<circle[^>]*? cx="(-?[\d.]+)" cy="(-?[\d.]+)"', text)]
    for box in re.findall(r'<rect[^>]*? x="(-?[\d.]+)" y="(-?[\d.]+)" width="([\d.]+)" height="([\d.]+)"', text):
        x, y, w, h = map(float, box)
        if x or y:                                                                              # the one at 0, 0 is the sheet itself
            points += [(x, y), (x + w, y + h)]
    old = re.search(r'width="[\d.]+mm" height="[\d.]+mm" viewBox="([\d. -]+)"', text)
    if not old or not points:
        return
    x0, y0, width, height = map(float, old[1].split())
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    left_, top = max(x0, min(xs) - 6), max(y0, min(ys) - 6)
    wide, high = min(x0 + width, max(xs) + 6) - left_, min(y0 + height, max(ys) + 6) - top
    if wide > 0 and high > 0:
        file.write_text(text.replace(old[0], f'width="{wide:.2f}mm" height="{high:.2f}mm" viewBox="{left_:.3f} {top:.3f} {wide:.3f} {high:.3f}"', 1), encoding="utf-8")


def from_kicad(now):
    """{"pictures": {"board"/"schematic": [(title, data URI)]}, "stats", "parts", "missing": [words]}"""
    got = {"pictures": {"board": [], "schematic": []}, "stats": None, "parts": [], "missing": []}
    if not now:
        return got
    from .kicad_cli.runner import KiCad
    try:
        kicad = KiCad()
    except Exception as exc:  # noqa: BLE001 - no KiCad, or one that does not answer: the page is made without it
        got["missing"].append(f"Pictures, board figures and parts need KiCad, which was not found: {exc}")
        return got
    with tempfile.TemporaryDirectory() as temp:
        temp, jobs = Path(temp), []
        board, schematic = now.get(BOARD), now.get(SCHEMATIC)
        if board:
            layers = re.findall(r'^\s*\(\d+ "([^"]+\.Cu)"', board.read_text(encoding="utf-8"), re.M)
            plot = ["pcb", "export", "svg", "--mode-single", "--page-size-mode", "2", "--exclude-drawing-sheet"]
            jobs.append(("3D view", temp / "view.png", ["pcb", "render", "--quality", "high", "--width", "1400", "--height", "1000"], board))
            for layer in layers:
                side = layer[0] if layer in ("F.Cu", "B.Cu") else None
                shown = f"{layer},{side}.Mask,{side}.Silkscreen,Edge.Cuts" if side else f"{layer},Edge.Cuts"
                title = {"F": "Front", "B": "Back, seen from the back"}.get(side, f"Inner layer {layer.removesuffix('.Cu')}")
                jobs.append((title, temp / f"{layer}.svg", [*plot, "--layers", shown, *(["--mirror"] if side == "B" else [])], board))
            jobs.append(("board figures", temp / "stats.json", ["pcb", "export", "stats", "--format", "json"], board))
        if schematic:
            (temp / "sheets").mkdir()
            jobs.append(("schematic", temp / "sheets", ["sch", "export", "svg", "--exclude-drawing-sheet", "--no-background-color"], schematic))
            jobs.append(("parts list", temp / "parts.csv", ["sch", "export", "bom", "--fields", PART_FIELDS, "--labels", PART_FIELDS, "--group-by", "Value,Footprint,MPN,DNP"], schematic))

        def run(job):
            title, output, args, source = job
            try:
                result = kicad._run([*args, "--output", str(output), str(source)])
                made = any(output.iterdir()) if output.is_dir() else output.is_file()
                return None if made and result.returncode == 0 else f"{title}: KiCad made none ({(result.stderr or result.stdout).strip()[-200:]})"
            except Exception as exc:  # noqa: BLE001 - one missing picture must not cost the page
                return f"{title}: {exc}"

        with ThreadPoolExecutor(3) as pool:
            for job, wrong in zip(jobs, pool.map(run, jobs)):
                title, output, _, source = job
                if wrong:
                    got["missing"].append(wrong)
                elif title == "board figures":
                    got["stats"] = load(output)
                elif title == "parts list":
                    with output.open(encoding="utf-8-sig", newline="") as f:
                        got["parts"] = list(csv.DictReader(f))
                elif title == "schematic":
                    first = f"{source.stem}.svg"
                    for sheet in sorted(output.glob("*.svg"), key=lambda p: (p.name != first, p.name)):
                        crop(sheet)
                        got["pictures"]["schematic"].append((sheet.stem, uri(sheet)))
                else:
                    got["pictures"]["board"].append((title, uri(output)))
    return got


# ---- the page -------------------------------------------------------------------------------------------------------------------------------

def inline(text):
    """Links, bold and code of one line. Everything else is shown as it is written; other links than relative and https ones stay text."""
    def link(m):
        words, target = m[1], html.unescape(m[2])
        safe = re.match(r"https?://", target) or not re.match(r"[a-zA-Z][\w+.-]*:|//", target)
        return f'<a href="{e(target)}">{words}</a>' if safe else m[0]
    out = e(text.replace("\\|", "|"), quote=False)
    codes = []
    out = re.sub(r"`([^`]+)`", lambda m: codes.append(m[1]) or f"\0{len(codes) - 1}\0", out)
    out = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    return re.sub(r"\0(\d+)\0", lambda m: f"<code>{codes[int(m[1])]}</code>", out)


def drawn(text, folder):
    """The pictures that a text links, as `![title](file.png)` or as a plain link: [(title, data URI)]"""
    found = {}
    for title, l in re.findall(r"\[([^\]]*)\]\(([^)\s]+)\)", text):
        file = folder / unquote(l)
        if file.suffix.lower() in KINDS and not re.match(r"[a-z]+:", l) and file.is_file():
            found.setdefault(l, (title or file.name, uri(file)))
    return list(found.values())


def views(text, folder):
    """The 3D views that a text links, `[3D view](view/index.html)`: [(title, one page with its scripts inside)]. Nothing in them is loaded from outside."""
    found, base = {}, folder.resolve()
    for title, l in re.findall(r"\[([^\]]*)\]\(([^)\s]+)\)", text):
        file = folder / unquote(l)
        if file.suffix.lower() != ".html" or re.match(r"[a-z]+:", l) or not file.is_file() or not file.resolve().is_relative_to(base):
            continue

        def inside(m, file=file):
            part = file.parent / unquote(m[1])
            own = not re.match(r"[a-z]*:|/", m[1]) and part.is_file() and part.resolve().is_relative_to(base)
            return "<script>" + re.sub(r"</(script)", r"<\\/\1", part.read_text(encoding="utf-8"), flags=re.I) + "</script>" if own else ""

        page = re.sub(r"<link\b[^>]*>", "", file.read_text(encoding="utf-8"))
        found.setdefault(l, (title or file.name, re.sub(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>\s*</script>", inside, page)))
    return list(found.values())


def shown(found):
    """Each view in a frame of its own: it may run its script, but it cannot reach the report around it."""
    return "".join(f'<figure class="view"><iframe sandbox="allow-scripts" title="{e(t)}" srcdoc="{e(page)}"></iframe><figcaption>{e(t)}</figcaption></figure>' for t, page in found)


def blocks(body, folder, board=None):
    """Paragraphs, lists, tables, pictures and diagrams of a section. With the file of the board, its diagram is arranged like it."""
    out, body, at = [], re.sub(r"<!--.*?-->", "", body, flags=re.S), 0
    for m in block_diagram.FENCE.finditer(body):
        out += [written(body[at:m.start()], folder), fenced(m[2], m[3], board)]
        at = m.end()
    return "\n".join(o for o in [*out, written(body[at:], folder)] if o)


def fenced(language, text, board=None):
    """What stands between ``` marks: a diagram, or text whose spaces and lines count."""
    if language.lower() != "mermaid":
        return f'<pre class="wide">{e(text.rstrip())}</pre>'
    try:
        return block_diagram.figure(text, board)
    except ValueError as exc:
        return f'<p class="warn">This block diagram cannot be drawn: {e(str(exc))}.</p><pre class="wide">{e(text.rstrip())}</pre>'


def written(body, folder):
    out = []
    for block in re.split(r"\n\s*\n", body.strip()):
        if not block.strip():
            continue
        lines = block.strip().splitlines()
        if all(re.fullmatch(r"\s*!\[[^\]]*\]\([^)\s]+\)\s*", l) for l in lines):
            out.append(gallery(drawn(block, folder), "own"))
            continue
        if lines[0].lstrip().startswith("|"):
            head, body_rows = report.rows(block)
            out.append(table(head[0], [[inline(c) for c in r] for r in body_rows]))
        elif re.match(r"\s*[-*] ", lines[0]):
            items = []
            for line in lines:
                if re.match(r"\s*[-*] ", line):
                    items.append(re.sub(r"^\s*[-*] ", "", line))
                else:
                    items[-1] += " " + line.strip()
            out.append("<ul>" + "".join(f"<li>{inline(i)}</li>" for i in items) + "</ul>")
        else:
            out.append(f"<p>{inline(' '.join(l.strip() for l in lines))}</p>")
    return "\n".join(out)


def fingerprints(text, folder):
    """(name, start of its SHA-256) of every file that a text links: an approval holds for these files only."""
    found = [l for l in dict.fromkeys(report.links(text)) if (folder / unquote(l)).is_file()]
    return [f"{unquote(l)} (SHA-256 {sha(folder / unquote(l))[:12]})" for l in found]


def asks(body, folder, name, made):
    """The section "Needs you", with a field for each answer. Nothing is chosen beforehand, and nothing leaves the page but by the user's own copy."""
    out, n, suggested, approval = [], 0, False, False
    for i in report.asked(body):
        if isinstance(i, str):
            out.append(blocks(i, folder))
            continue
        below = "" if i["choices"] or not i["below"] else "<ul>" + "".join(f"<li>{inline(b)}</li>" for b in i["below"]) + "</ul>"
        if i["kind"] == "nothing":
            out.append(f"<p>{inline(i['text'])}</p>{below}")
            continue
        n += 1
        files, choices = [], [(c, s, inline(c)) for c, s in i["choices"]]
        if i["kind"] == "approval":
            approval, files = True, fingerprints(i["text"], folder)
            choices = [("I approve", False, "I approve"), ("Change this first", False, "Change this first")]
        suggested = suggested or any(s for _, s, _ in choices)
        label = {"approval": "What to change, or a remark", "question": "Your own answer, or a remark" if choices else "Your answer", "to do": "Remark, if you have one"}[i["kind"]]
        buttons = "".join(f'<label><input type="radio" name="q{n}" value="{e(report.words(c))}"{" data-suggested" if s else ""}><span>{shown}{" <em>suggested</em>" if s else ""}</span></label>' for c, s, shown in choices)
        out.append(f'<div class="ask" role="group" aria-labelledby="ask{n}" data-kind="{i["kind"].replace(" ", "-")}" data-title="{e(i["title"])}" data-files="{e(chr(10).join(files))}"><p id="ask{n}">{n}. {inline(i["text"])}</p>{below}'
                   + (f'<div class="choices">{buttons}</div>' if buttons else "") + f'<label class="own"><span>{label}</span><textarea rows="1"></textarea></label></div>')
    if not n:
        return "".join(out)
    return (f'<form id="answers" autocomplete="off" data-project="{e(name)}" data-made="{e(made)}">' + "".join(out) + '<p class="act">' + ('<button type="button" id="rest">Use the suggestions for the rest</button>' if suggested else "")
            + '<button type="button" id="copy" class="main">Copy answers</button><button type="reset">Clear</button><output id="said"></output></p>'
            + '<p class="note">Nothing is sent from this page. Copy your answers and paste them into the chat with your AI. ' + ("An approval counts only there. " if approval else "") + "Your entries are lost when you reload the page.</p>"
            + '<label class="own" id="text" hidden><span>This is the text to paste into the chat</span><textarea rows="10" readonly></textarea></label></form>')


def stops(states):
    """The three places where the user decides."""
    here, _ = report.place(states)
    out = []
    for n, (step, (you, why)) in enumerate(report.STOPS.items(), 1):
        s = states.get(step)
        kind, word = ("done", "passed") if s in ("done", "skipped") else ("needs-you", "waits for you now") if s == "needs you" else ("not-started", "comes next" if step == here else "still to come")
        out.append(f'<li class="s-{kind}"><b>Stop {n}: {e(you)}.</b> {e(why)} <span class="pill">{word}</span></li>')
    return f'<ul class="stops" aria-label="Where the work stops and waits for you">{"".join(out)}</ul>'


def table(head, body, kind=""):
    return (f'<div class="wide"><table class="{kind}"><thead><tr>' + "".join(f'<th scope="col">{e(h)}</th>' for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body) + "</tbody></table></div>")


def flag(kind, words):
    return f'<span class="flag {kind}"><i aria-hidden="true">{ {"good": "✓", "tight": "!", "bad": "✕", "none": "–"}[kind]}</i>{e(words)}</span>'


def pill(state):
    return f'<span class="pill s-{(state or "problem").replace(" ", "-")}"><i aria-hidden="true">{MARKS.get(state, "?")}</i>{e(state or "unknown")}</span>'


def steps_section(steps, folder, now):
    out = []
    for name, cell, result, evidence in steps:
        said = []
        for words, l in dict.fromkeys(re.findall(r"\[([^\]]+)\]\(([^)#\s]+)", evidence)):
            file = folder / unquote(l)
            if file.suffix == ".json" and not re.match(r"[a-z]+:", l) and file.is_file():
                got = facts(file, now, ABOUT.get(name))
                if got:
                    said.append(f'<div class="says">{e(big(words))}: ' + " ".join(flag(*f) for f in got) + "</div>")
        out.append([f"<b>{e(name)}</b>", pill(report.state(cell)), inline(result), (inline(evidence) + "".join(said)) or '<span class="dim">none</span>'])
    return table(["Step", "State", "Result", "Evidence, and what those files say themselves"], out, "steps")


def numbers_section(rows):
    out = [[f"<b>{inline(r[0])}</b>", *(f'<span class="{"dim" if re.match(r"not |none|-$|–$", c, re.I) else ""}">{inline(c)}</span>' for c in r[1:5]), flag(*margin(r)), inline(r[5])] for r in rows]
    if not out:
        return "<p>No requirement with a number is written down yet.</p>"
    return (table(["Requirement", "Needed", "Calculated", "Simulated", "Measured", "Margin", "Evidence"], out)
            + f'<p class="note">The margin is worked out by the program from the cells to its left: the worst number in the best column there is (measured, then simulated, then calculated). '
              f'The share is of the limit, or of half the width between two limits. “!” marks less than {TIGHT:.0%}.</p>')


def plain(name):
    return str(name).replace("_", " ")


def big(text):
    return text[:1].upper() + text[1:]


def track(bounds, values, say):
    """One line per value: the dots are the corners, the red part is beyond a limit."""
    low, high = bounds.get("min"), bounds.get("max")
    ends = [*values.values(), *bounds.values()]
    a, b = (min(ends), max(ends)) if len(bounds) == 2 else (min(0, *ends), max(0, *ends))
    room = (b - a or abs(b) or 1) * 0.12
    a, b = a - (room if len(bounds) == 2 or a < 0 else 0), b + room
    at = lambda v: 6 + 228 * (v - a) / (b - a)  # noqa: E731
    out = ['<rect class="lane" x="6" y="11" width="228" height="6"/>']
    if high is not None:
        out.append(f'<rect class="out" x="{at(high):.1f}" y="11" width="{234 - at(high):.1f}" height="6"/><line x1="{at(high):.1f}" x2="{at(high):.1f}" y1="4" y2="24"/>')
    if low is not None:
        out.append(f'<rect class="out" x="6" y="11" width="{at(low) - 6:.1f}" height="6"/><line x1="{at(low):.1f}" x2="{at(low):.1f}" y1="4" y2="24"/>')
    out += [f'<circle cx="{at(v):.1f}" cy="14" r="5"><title>{e(plain(c))}: {e(say(v))}</title></circle>' for c, v in values.items()]
    return f'<svg class="track" viewBox="0 0 240 28" role="img" aria-label="{e("; ".join(f"{plain(c)} {say(v)}" for c, v in values.items()))}">{"".join(out)}</svg>'


def ticks(a, b, log):
    if log:
        decades = range(math.ceil(a - 1e-9), math.floor(b + 1e-9) + 1)
        if len(decades) < 3:                                                                    # too few powers of ten to read a value from
            return [t for d in range(math.floor(a), math.ceil(b) + 1) for t in (d + math.log10(k) for k in (1, 2, 5)) if a - 1e-9 <= t <= b + 1e-9]
        return [float(d) for d in decades][::max(1, len(decades) // 6)]
    step = 10 ** math.floor(math.log10((b - a) / 4))
    step *= next(k for k in (1, 2, 5, 10) if (b - a) / (step * k) <= 5)
    return [n * step for n in range(math.ceil(a / step - 1e-9), math.floor(b / step + 1e-9) + 1)]


def thin(points, most=300):
    """Fewer points for the picture, with the lowest and the highest of each stretch kept, so that no spike is lost."""
    if len(points) <= 2 * most:
        return points
    size, out = len(points) / most, []
    for k in range(most):
        part = points[int(k * size):int((k + 1) * size)]
        out += sorted({min(part, key=lambda p: p[1]), max(part, key=lambda p: p[1])})
    return [points[0], *out, points[-1]]


def chart(title, x_unit, y_unit, series, first, log_x=False, log_y=False):
    """A line for each corner, the nominal one on top."""
    flat = lambda v, log: math.log10(v) if log else v  # noqa: E731
    lines = {c: thin([(flat(x, log_x), flat(y, log_y)) for x, y in pts if math.isfinite(x) and math.isfinite(y) and (x > 0 or not log_x) and (y > 0 or not log_y)]) for c, pts in series.items()}
    lines = {c: pts for c, pts in lines.items() if len(pts) > 1}
    if first not in lines:
        return ""
    xs, ys = [p[0] for pts in lines.values() for p in pts], [p[1] for pts in lines.values() for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if not log_y and 0 < y0 < y1 / 2:
        y0 = 0
    if y1 - y0 <= 1e-9 * max(abs(y0), abs(y1), 1e-300):
        pad = abs(y1) * 0.1 or 1
        y0, y1 = y0 - pad, y1 + pad
    if x1 <= x0:
        return ""
    y1 += (y1 - y0) * 0.06
    px, py = lambda x: 74 + 516 * (x - x0) / (x1 - x0), lambda y: 206 - 190 * (y - y0) / (y1 - y0)
    label = lambda v, u, log: show(10 ** v if log else v, u).strip()  # noqa: E731
    out = [f'<line class="grid" x1="74" x2="590" y1="{py(v):.1f}" y2="{py(v):.1f}"/><text x="66" y="{py(v) + 4:.1f}" text-anchor="end">{e(label(v, y_unit, log_y))}</text>' for v in ticks(y0, y1, log_y)]
    out += [f'<text x="{px(v):.1f}" y="226" text-anchor="middle">{e(label(v, x_unit, log_x))}</text>' for v in ticks(x0, x1, log_x)]
    path = lambda pts: "M" + "L".join(f"{px(x):.1f} {py(y):.1f}" for x, y in pts)  # noqa: E731
    out += [f'<path class="other" d="{path(pts)}"><title>{e(plain(c))}</title></path>' for c, pts in lines.items() if c != first]
    out.append(f'<path class="first" d="{path(lines[first])}"/><line class="cross" y1="16" y2="206"/><circle class="cross" r="4"/>')
    spots = json.dumps([[round(px(x), 1), round(py(y), 1), f"{label(x, x_unit, log_x)}: {label(y, y_unit, log_y)}"] for x, y in lines[first]], ensure_ascii=False)
    others = [plain(c) for c in lines if c != first]
    key = f'<span class="key first"></span>{e(plain(first))}' + (f' <span class="key other"></span>{e(", ".join(others) if len(others) < 4 else f"{len(others)} other corners")}' if others else "")
    return f'<figure class="chart"><figcaption><b>{e(title)}</b><span class="legend">{key}</span><output></output></figcaption><svg viewBox="0 0 616 234" role="img" aria-label="{e(title)}" data-spots="{e(spots)}">{"".join(out)}</svg></figure>'


def signal(name):
    """(what a saved ngspice vector is, its unit, its sign)"""
    if m := re.fullmatch(r"v\((?:n_)?(.+)\)", name):
        return f"Voltage at {m[1].upper()}", "V", 1
    if m := re.fullmatch(r"(.+)#branch", name):
        return f"Current from {m[1].upper()}", "A", -1                                       # ngspice counts it into the plus pin
    if m := re.fullmatch(r"@.(.+)\[(.+)\]", name):
        return f"{m[1].upper()}: {m[2]}", {"p": "W", "i": "A", "id": "A", "ic": "A", "vds": "V", "vbe": "V"}.get(m[2], ""), 1
    if m := re.fullmatch(r"(.+) \[(.+)\]", name):                                               # a script's own name for a curve
        return m[1], m[2], 1
    return name, "", 1


def waves(folder, corners, most=8):
    """The curves over time or frequency that the run kept beside its results."""
    first = "nominal" if "nominal" in corners else next(iter(corners), None)
    curves = {}
    for corner in [first, *[c for c in corners if c != first]][:12]:
        data = load(folder / f"{corner}.vectors.json") if corner else None
        for a in (data or {}).get("analyses", []):
            for name, values in a["vectors"].items():
                if a["type"] != "op" and a.get("x") and len(values) == len(a["x"]) > 1:
                    curves.setdefault((a["id"], a["type"], name), {})[corner] = (a["x"], values)
    out = []
    for (run, kind, name), by_corner in curves.items():
        title, base, sign = signal(name)
        series = {}
        for corner, (xs, values) in by_corner.items():
            if kind == "ac":
                size = [abs(complex(*v) if isinstance(v, list) else v) for v in values]
                values, unit_ = [20 * math.log10(v) if v > 0 else -math.inf for v in size], "dB" if base == "dB" else f"dB{base}"
            else:
                values, unit_ = [sign * (abs(complex(*v)) if isinstance(v, list) else v) for v in values], base
            series[corner] = [((abs(complex(*x)) if isinstance(x, list) else x), v) for x, v in zip(xs, values)]
        words = {"ac": "in dB over frequency" if not base else "over frequency", "noise": "over frequency", "tran": "over time"}.get(kind, "")
        out.append(chart(f"{title}, {words} ({plain(run)})", "s" if kind == "tran" else "Hz", unit_, series, first, kind != "tran", kind == "noise"))
    out = [c for c in out if c]
    return (f'<div class="gallery">{"".join(out[:most])}</div>' if out else "") + (f"<p>{len(out) - most} more curves are in the files.</p>" if len(out) > most else "")


PARTS = {"C": "Capacitors", "D": "Diodes", "F": "Fuses", "J": "Plugs", "K": "Relays", "L": "Coils", "LS": "Speakers", "Q": "Transistors", "R": "Resistors", "RV": "Varistors", "SW": "Switches", "TP": "Test points", "U": "Chips", "Y": "Crystals"}
LACKS = re.compile(r"\b[Dd]oes not (?:show|prove|cover|include|model)|\bNOT\b|\bnot (?:shown|proven|modell?ed|included|simulated)\b|\bcannot (?:show|prove)")


def kinds(refs):
    """Names of parts by kind, short: {"Capacitors": "C1 to C6, C8"}"""
    found = {}
    for ref in refs:
        m = re.fullmatch(r"([A-Za-z]+)(\d+)", ref)
        found.setdefault(m[1] if m else "", []).append(int(m[2]) if m else ref)
    out = {}
    for kind, names in sorted(found.items(), key=lambda f: (f[0] not in PARTS, PARTS.get(f[0], f[0]))):
        names, words = sorted(names, key=lambda n: (str(type(n)), n)), []
        while names:
            run = [names.pop(0)]
            while kind and names and names[0] == run[-1] + 1:
                run.append(names.pop(0))
            words += [f"{kind}{run[0]} to {kind}{run[-1]}"] if len(run) > 2 else [f"{kind}{n}" for n in run]
        out[PARTS.get(kind, f"Other parts ({kind})" if kind else "Other parts")] = ", ".join(words)
    return out


def sentences(text):
    """Whole sentences; abbreviations, decimals and brackets stay together."""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"[(\[]|[)\]]|\.(?=\s+[A-Z])", text):
        depth = max(0, depth + {"(": 1, "[": 1, ")": -1, "]": -1}.get(m[0], 0))
        if m[0] == "." and not depth:
            out.append(text[start:m.end()].strip())
            start = m.end()
    return [s for s in [*out, text[start:].strip()] if s]


def coverage(runs):
    """What the simulation holds and what it does not, once for all runs. `runs`: {name: the "coverage" of its results}"""
    runs = {n: c for n, c in runs.items() if isinstance(c, dict)}
    inside = {r for c in runs.values() for r in c.get("modelled") or []}
    why, models = {}, {}
    for name, c in runs.items():
        for ref, reason in (c.get("excluded") or {}).items():
            if ref not in inside:                                                                   # a part that is in another run is not missing
                why.setdefault(ref, []).append(str(reason).strip().rstrip("."))
        for model, v in (c.get("models") or {}).items():
            words = re.sub(r"^authored:\s*", "", str(v.get("basis") or v.get("source_file") or v.get("origin")).strip())
            models.setdefault((model, v.get("origin") == "vendor_evidence", words), []).append(name)
    if not inside and not why and not models:
        return ""
    out, reasons = ["<h3>What is in the simulation, and what is not</h3>"], {}
    for ref, given in why.items():
        reasons.setdefault(max(given, key=given.count), []).append(ref)
    if inside:
        out.append(f"<h4>In it: {len(inside)} of {len(inside) + len(why)} parts</h4>" + table(["Kind", "Parts"], [[e(k), e(v)] for k, v in kinds(inside).items()], "cover"))
    else:
        out.append('<p class="note">These files do not record which parts are in the simulation.</p>')
    if reasons:
        out.append(f"<h4>Not in it: {len(why)} part{'s' * (len(why) > 1)}, and why</h4>" + table(["Why it was left out", "Parts"], [[e(big(r)), e(", ".join(kinds(refs).values()))] for r, refs in sorted(reasons.items(), key=lambda x: -len(x[1]))], "cover")
                   + ('<p class="note">A fixture is a stand-in for something outside the board, such as the adapter: a source or a load with the values that were given to it.</p>' if "fixture" in " ".join(reasons).lower() else ""))
    lacks = [(m, s) for m, _, words in models for s in sentences(words) if LACKS.search(s)]
    if lacks:
        out.append("<h4>What the models cannot show</h4><ul>" + "".join(f"<li><b>{e(m)}:</b> {e(s)}</li>" for m, s in dict.fromkeys(lacks)) + "</ul>")
    if models:
        own, body = sum(not vendor for _, vendor, _ in models), []
        double = {m for m, *_ in models if sum(k[0] == m for k in models) > 1}
        for (model, vendor, words), names in sorted(models.items(), key=lambda m: m[0][0].lower()):
            said = [s for s in sentences(words) if not LACKS.search(s)] or [words]
            first, rest = said[0], said[1:]
            cut = re.search(r"(?<=.{25})(?: \(|; )", first)
            if len(first) > 140 and cut:
                first, rest = first[:cut.start()], [first[cut.start():].strip(" ;"), *rest]
            more = f"<details><summary>Details</summary><ul>{''.join(f'<li>{e(r)}</li>' for r in rest)}</ul></details>" if rest else ""
            body.append([f"<b>{e(model)}</b>" + (f"<br><small>in {e(', '.join(names))}</small>" if model in double else ""), flag("good", "the maker's") if vendor else flag("none", "our own"), e(big(first)) + more])
        out.append(f"<h4>Models: {own} of {len(models)} are our own, not the makers'</h4>" + table(["Model", "From", "What it is based on"], body, "models")
                   + ('<p class="note">A value can stay within its limit here and still be wrong if our own model is wrong. The first board has to be measured.</p>' if own else ""))
    return "".join(out)


SOLVERS = {"tools.thermal": "our own 3D heat solver (tools.thermal), not a commercial program. It is tested against five textbook cases",
           "tools.emi": "our own field solver (tools.emi), not a commercial program. It is tested against ten textbook cases"}


def ran(results):
    """What calculated these results, and when, in one line. What a file does not record is not guessed."""
    said, silent = {}, 0
    for data in results:
        name = data.get("solver") if data.get("type") == "margins" else data.get("engine")
        if not isinstance(name, str) or not name.strip():
            silent += 1
            continue
        engine = re.fullmatch(r"ngspice-(\S+)", name)
        words = f"ngspice {engine[1]}, the free circuit simulator that comes with KiCad, started by tools.simulation" if engine else SOLVERS.get(name.strip(), name.strip())
        said.setdefault(words, set()).add(data["date"] if isinstance(data.get("date"), str) else None)
    lines = []
    for words, days in said.items():
        known = sorted(d for d in days if d)
        lines.append(f"<b>Run with</b> {e(words)}. " + (f"Date: {e(known[0])}{' to ' + e(known[-1]) if len(known) > 1 else ''}{' (not recorded in every file)' if None in days else ''}." if known else "Date not recorded."))
    if silent:
        lines.append("<b>Run with:</b> not recorded" + ("." if silent == len(results) else f" in {silent} of {len(results)} files."))
    return "".join(f'<p class="ran">{l}</p>' for l in lines)


def simulation_section(text, folder):
    out, runs = [], []
    named = {}
    for words, l in re.findall(r"\[([^\]]+)\]\(([^)\s]+)\)", text):
        named.setdefault(l.split("#")[0], words)
    found = {l: load(folder / unquote(l)) for l in named if l.endswith(".json") and not re.match(r"[a-z]+:", l) and (folder / unquote(l)).is_file()}
    found = {l: data for l, data in found.items() if isinstance(data, dict) and isinstance(data.get("measures"), dict)}
    for l, data in found.items():
        file = folder / unquote(l)
        body, corners = [], data.get("corners", {})
        limited = any(m.get("bounds") or m.get("errors") for m in data["measures"].values())
        for name, m in data["measures"].items():
            base, bounds, values = m.get("unit", ""), m.get("bounds", {}), m.get("values", {})
            say = lambda v, base=base: show(v, base) if base in BASE else f"{v:.4g} {base}"  # noqa: E731
            wanted = f"{say(bounds['min'])} to {say(bounds['max'])}" if len(bounds) == 2 else "".join({"min": "at least ", "max": "at most "}[k] + say(v) for k, v in bounds.items())
            ends = [f"{e(say(values[c]))}<br><small>{e(plain(c))}</small>" for c in (min(values, key=values.get), max(values, key=values.get))] if values else ["–", "–"]
            if m.get("errors"):
                room = flag("bad", "no result at " + ", ".join(map(plain, m["errors"])))
            elif values and bounds:
                gap, share = left((bounds.get("min"), bounds.get("max"), base), values.values())
                part = f" ({abs(share):.0%})" if share is not None else ""
                room = flag("bad" if gap < 0 or not m.get("passed") else "tight" if share is not None and share < TIGHT else "good", (f"{say(-gap)} over" if gap < 0 else f"{say(gap)} left") + part)
            else:
                room = flag("none", "no limit")
            row = [f"<b>{e(big(plain(name)))}</b><br><small>{e(str(m.get('requirement', '')))}</small>", e(wanted), *ends, track(bounds, values, say) if values and bounds else "", room]
            body.append(row if limited else [row[0], *ends])
        failed = data.get("failed_measures", [])
        good = f"all {len(body)} values stay within their limits" if len(body) > 1 else "the value stays within its limit"
        verdict = flag("none", "no limit was given") if not limited and data.get("passed") else flag("good", good) if data.get("passed") else flag("bad", f"{len(failed)} of {len(body)} values break a limit or have no result")
        inside = (data.get("coverage") or {}).get("modelled") or []
        runs.append((big(named[l]), l, verdict, len(body), len(corners), inside))
        broken = [plain(c) for c, r in corners.items() if "error" in r]
        title = f'<h3 id="run-{len(runs)}">{e(big(named[l]))}</h3>' if len(found) > 1 else "<h3>Results</h3>"
        names = ", ".join(map(plain, corners))
        names = f" ({e(names)})." if len(names) < 90 else f".</p><details><summary>The {len(corners)} corners</summary><ul>{''.join(f'<li>{e(plain(c))}</li>' for c in corners)}</ul></details><p>"
        out.append(title + f'<p>{verdict} Simulated at {len(corners)} corners{names} <a href="{e(l)}">All results</a>.</p>' + (f'<p>{flag("bad", "the simulation failed at " + ", ".join(broken))}</p>' if broken else "")
                   + table(["Value", "Limit", "Lowest", "Highest", "Each corner, and the limit", "Margin"] if limited else ["Value", "Lowest", "Highest"], body, "sim") + waves(file.parent, corners))
    every = {r for *_, inside in runs for r in inside}
    few = lambda inside: f"{len(inside)}<br><small>only {e(', '.join(kinds(inside).values()))}</small>" if len(inside) < len(every) and len(inside) <= 12 else str(len(inside) or "–")  # noqa: E731
    if len(runs) > 1:
        out.insert(0, f"<h3>The {len(runs)} runs</h3>" + table(["Run", "Result", "Corners", *(["Parts in it"] if every else [])], [[f'<a href="#run-{n}">{e(name)}</a>', verdict, str(corners), *([few(inside)] if every else [])] for n, (name, _, verdict, _, corners, inside) in enumerate(runs, 1)], "cover"))
    out.insert(len(runs) > 1, coverage({name + (f" ({l})" if [r[0] for r in runs].count(name) > 1 else ""): found[l].get("coverage") for name, l, *_ in runs}))
    out.insert(0, ran(found.values()) if found else "")
    return "".join(out)


def tables(evidence, folder):
    """The files of tools.margins that a cell links: [(link, content)]"""
    found = [(l, load(folder / unquote(l))) for l in dict.fromkeys(report.links(evidence)) if l.endswith(".json") and (folder / unquote(l)).is_file()]
    return [(l, d) for l, d in found if isinstance(d, dict) and d.get("type") == "margins"]


def margins_table(data):
    unit, little = data["unit"], margins.LITTLE[data["unit"]]
    situations = list(dict.fromkeys(s for r in data["rows"] for s in r["values"]))
    noise = unit == "dB"
    say = lambda v: f"{v:+.3g}" if noise else f"{v:.3g}"  # noqa: E731
    body = []
    for r in data["rows"]:
        cells = []
        for s in situations:
            if s not in r["values"]:
                cells.append('<span class="dim">–</span>')
                continue
            a, b = margins.ends(r["values"][s])
            words = say(a) if a == b else f"{say(a)} to {say(b)}"
            cells.append(flag("bad", words) if r["limit"] is not None and b > r["limit"] else e(words))
        gap = margins.room(r)
        body.append([f"<b>{e(r['name'])}</b>", *cells, "–" if r["limit"] is None else e(f"{r['limit']:g} {unit}"),
                     flag("none", "no limit") if gap is None else flag("bad" if gap < 0 else "tight" if gap < little else "good", "exactly at the limit" if gap == 0 else f"{abs(gap):.3g} {unit} {'over' if gap < 0 else 'left'}")])
    return (table(["" if noise else "Part", *map(big, situations), "Limit", "Worst case"], body, "heat")
            + f'<p class="note">{"dB over the limit; minus is good. " if noise else "°C. "}“!” marks less than {little} {unit} of room. {e(str(data.get("note") or ""))}</p>')


def case_warning(case):
    """For which surroundings a heat result holds. A case keeps the heat in, so a result for open air says nothing about a board in a case."""
    if case is None or case.strip().lower() == margins.OPEN:
        return (f'<p class="warn">{flag("tight", "Open air only")} <b>This holds for the board without a case.</b> In a case it gets hotter. '
                "If you want to put it into one, even later, say so first: it needs a new heat study.</p>")
    return f'<p class="warn">{flag("none", "This case only")} Calculated for: {e(case)}. Another case, other openings or another place needs a new heat study.</p>'


def animations(text, folder):
    """The section "Animations": every page it links runs in a frame of its own. A frame is only filled while it is on the screen, so that several of them do not all calculate at once."""
    return "".join(f'<figure class="view play"><iframe sandbox="allow-scripts" title="{e(t)}" data-page="{e(page)}"></iframe><figcaption>{e(t)}</figcaption></figure>' for t, page in views(text, folder))


def heat_section(text, folder, now):
    """Heat and radio noise: always there, so that nobody has to guess whether it was looked at."""
    if report.HEAT not in report.sections(text):
        return "<p>This report says nothing about it yet. That does not mean that nothing was calculated: ask the lead AI.</p>"
    known, out = report.estimates(text), []
    for name in report.ESTIMATES:
        state, result, evidence = known.get(name, ("not started", "", ""))
        found, pictures = tables(evidence, folder), drawn(evidence, folder)
        out.append(f"<h3>{e(name)}</h3><p>{pill(state)} {inline(result) or 'Not run yet.'}</p>" + (f"<p>{inline(evidence)}</p>" if evidence else "") + shown(views(evidence, folder)))
        for l, data in found:
            wrong = margins.faults(data)
            said = [f for f in facts(folder / unquote(l), now) if "made for" in f[1]]
            if BOARD in now and stale(data, BOARD, now[BOARD]):
                said = [("bad", "made for another board than the one linked here")]
            out.append(ran([data]) + (f'<div class="says">{" ".join(flag(*f) for f in said)}</div>' if said else "") + (f"<p>{flag('bad', l + ': ' + '; '.join(wrong))}</p>" if wrong else margins_table(data)))
        if name == "Heat" and state in ("done", "skipped"):
            cases = list(dict.fromkeys(d["case"] for _, d in found if not margins.faults(d) and d["unit"] == "°C"))
            out += [case_warning(c) for c in (cases if state == "done" else [None])]
            if state == "done" and not cases:
                out.append('<p class="warn">' + flag("tight", "Case not recorded") + " The linked files do not say whether this was calculated in open air or in a case. A board in a case needs a heat study with that case.</p>")
        if state == "done" and not found:
            out.append('<p class="ran"><b>Run with:</b> not recorded.</p><p class="note">No table of values is linked, only the text above.</p>')
        if pictures:
            out.append(gallery(pictures, "own"))
    return "".join(out) + '<p class="note">Both are calculated, not measured. Radio noise is an estimate of ±10 dB at best and never shows that a board passes a test.</p>'


def decisions_section(rows):
    if not rows:
        return "<p>None written down yet.</p>"
    return '<div class="cards">' + "".join(
        f'<article><h3>{inline(what)}</h3><p>{inline(why)}</p><dl><dt>Also considered</dt><dd>{inline(other)}</dd><dt>Decided by</dt><dd>{inline(who)}, {inline(day)}</dd></dl></article>'
        for day, what, why, other, who in rows) + "</div>"


def gallery(pictures, kind):
    return f'<div class="gallery {kind}">' + "".join(
        f'<figure><button type="button" class="zoom{" layer" if kind == "board" and t != "3D view" else ""}" aria-label="Enlarge: {e(t)}"><img src="{u}" alt="{e(t)}"></button><figcaption>{e(t)}</figcaption></figure>' for t, u in pictures) + "</div>"


def board_section(kicad, now):
    out, s = [], kicad["stats"]
    if s:
        try:
            b, holes = s["board"], sum(h["count"] for h in s["drill_holes"])
            size = [float(b[k].split()[0]) for k in ("width", "height")]
            tiles = [("Size", f"{size[0]:g} × {size[1]:g} mm"), ("Copper layers", str(sum(t != "3D view" for t, _ in kicad["pictures"]["board"]) or "–")), ("Parts", str(s["components"]["total"]["total"])),
                     ("On the back", str(s["components"]["total"]["back"])), ("Vias", str(sum(s["vias"].values()))), ("Drilled holes", str(holes)), ("Narrowest trace", b["min_track_width"]), ("Smallest gap", b["min_track_clearance"]), ("Smallest drill", b["min_drill_diameter"])]
            unit_ = lambda t: re.sub(r"(\.\d*?)0+(?= |$)", lambda m: m[1].rstrip("."), t)  # noqa: E731
            out.append('<dl class="tiles">' + "".join(f"<div><dt>{e(k)}</dt><dd>{e(unit_(v))}</dd></div>" for k, v in tiles) + "</dl>")
        except (KeyError, ValueError, TypeError, AttributeError):
            out.append(f"<p>{flag('tight', 'KiCad gave the board figures in a form this page does not know')}</p>")
    out.append(gallery(kicad["pictures"]["board"], "board"))
    return f'<p class="note">Read by KiCad from <code>{e(now[BOARD].name)}</code>, SHA-256 <code>{sha(now[BOARD])[:12]}</code>.</p>' + "".join(out)


def parts_section(parts):
    names = {"Reference": "Parts", "QUANTITY": "Number", "Value": "Value", "Footprint": "Footprint", "MPN": "Part number", "Manufacturer": "Manufacturer", "DNP": "Not fitted"}
    shown = [k for k in names if any((p.get(k) or "").strip() for p in parts)]
    cell = lambda p, k: e((p.get(k) or "").split(":")[-1] if k == "Footprint" else (p.get(k) or "").replace(",", ", "))  # noqa: E731
    out = table([names[k] for k in shown], [[cell(p, k) for k in shown] for p in parts], "parts")
    return out + ("" if "MPN" in shown else f'<p>{flag("tight", "the schematic holds no part numbers")}</p>')


def commit(folder):
    def git(*args):
        return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=20)
    try:
        last = git("log", "-1", "--format=%h, %cs", "--", ".")
        if last.returncode or not last.stdout.strip():
            return "not in Git yet"
        return f"commit {last.stdout.strip()}" + (", changed since" if git("status", "--porcelain", "--", ".").stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return "Git not available"


def build(folder, kicad=True, bad=None, when=None):
    """(the page, what is missing in it). `bad`: the faults that the check found, to be shown on top."""
    folder = Path(folder)
    text = (folder / "REPORT.md").read_text(encoding="utf-8")
    bad = report.late(folder) + report.problems(text, folder) if bad is None else bad
    parts = report.sections(text)
    if any(name not in parts for name in (*report.TABLES, *report.LISTS)):
        raise ValueError("REPORT.md lacks sections: " + "; ".join(bad))
    data = {name: [r for r in report.rows(parts[name])[1] if len(r) == len(head)] for name, head in report.TABLES.items()}
    now = current(data["Steps"], folder)
    got = from_kicad(now) if kicad else {"pictures": {"board": [], "schematic": []}, "stats": None, "parts": [], "missing": ["Pictures, board figures and parts were left out (--without-kicad)."]}
    title = re.search(r"^# (?:Report:\s*)?(.+)$", text, re.M)
    title = title[1].strip() if title else folder.resolve().name
    short = re.search(r"\*\*In short:\*\*\s*(.+?)(?=\n\s*\n)", text, re.S)
    states = [(r[0], report.state(r[1])) for r in data["Steps"]]
    here, _ = report.place(dict(states))
    made = (when or datetime.now()).strftime("%Y-%m-%d %H:%M")
    done, skipped = (sum(s == w for _, s in states) for w in ("done", "skipped"))
    waiting = not re.fullmatch(r"\s*(-\s*nothing[^\n]*)?\s*", parts["Needs you"], re.I)

    body = []
    add = lambda name, content, id_=None: body.append((name, id_ or re.sub(r"\W+", "-", name.lower()), content)) if content else None  # noqa: E731
    add("How it works", blocks(parts["How it works"], folder, now.get(BOARD)) if report.UNWRITTEN not in parts["How it works"] else "<p>Not written yet.</p>")
    for name in parts:
        if name not in (*report.TABLES, *report.LISTS, report.HEAT, "Program"):
            add(name, blocks(parts[name], folder) + (animations(parts[name], folder) if name == "Animations" else ""), "more-" + re.sub(r"\W+", "-", name.lower()))
    later = {n: "<p>Not made yet.</p>" if s in ("not started", "in work", "skipped") else "<p><b>Not shown:</b> REPORT.md does not link its KiCad file as evidence.</p>" for n, s in states}
    add("Design choices", decisions_section(data["Decisions"]))
    add("Schematic", gallery(got["pictures"]["schematic"], "schematic") if got["pictures"]["schematic"] else later["Schematic"] if SCHEMATIC not in now else "")
    add("Board", board_section(got, now) if BOARD in now else later["Board"])
    add("Program", blocks(parts.get("Program", ""), folder))
    why, evidence = next(((r[2], r[3]) for r in data["Steps"] if r[0] == "Simulation"), ("", ""))
    plots, results = drawn(evidence, folder), simulation_section(text, folder)
    listed = 'id="run-1"' in results                                                             # the runs have their own table then
    words = f"<p>{inline(why) or 'Not run yet.'}</p>" + (f"<p>Results: {inline(evidence)}</p>" if evidence and not listed else "")
    add("Simulation", words + results + (gallery(plots, "own") if plots else ""))
    add(report.HEAT, heat_section(text, folder, now))
    add("Requirements and margins", numbers_section(data["Numbers"]))
    add("Risks", blocks(parts["Risks"], folder))
    add("Steps and evidence", steps_section(data["Steps"], folder, now))
    add("Parts", parts_section(got["parts"]) if got["parts"] else "")
    add("Changes", blocks(parts["Changes"], folder))

    alerts = ""
    if bad:
        alerts += '<section class="alert bad"><h2>The check found faults in this report</h2><ul>' + "".join(f"<li>{e(b)}</li>" for b in bad) + "</ul></section>"
    if got["missing"]:
        alerts += '<section class="alert"><h2>Missing on this page</h2><ul>' + "".join(f"<li>{e(m)}</li>" for m in got["missing"]) + "</ul></section>"
    stepper = "".join(f'<li class="s-{(s or "problem").replace(" ", "-")}"{" aria-current=" + chr(34) + "step" + chr(34) if n == here else ""} title="{e(n)}: {e(s or "unknown")}"><i aria-hidden="true">{MARKS.get(s, "?")}</i><span>{e(n)}</span><b class="sr">: {e(s or "unknown")}</b>{"<em>we are here</em>" if n == here else ""}</li>' for n, s in states)
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'">
<title>{e(title)}: design report</title>
<style>{STYLE}</style>
</head>
<body>
<header>
<p class="over">Design report</p>
<h1>{e(title)}</h1>
<p class="short">{inline(" ".join(short[1].split())) if short and "(what this is" not in short[1] else "This project has just begun."}</p>
<ol class="stepper" style="--n:{len(states)}">{stepper}</ol>
{stops(dict(states))}
<p class="meta"><b>{done} of {len(states)} steps done</b>{f", {skipped} skipped" if skipped else ""} · made {made} from <a href="REPORT.md">REPORT.md</a>, {e(commit(folder))}{' · official: <a href="CURRENT.md">CURRENT.md</a>' if (folder / "CURRENT.md").is_file() else ""}</p>
</header>
<nav>{"".join(f'<a href="#{i}">{e(n)}</a>' for n, i, _ in body)}</nav>
<main>
{alerts}
<section class="{'needs' if waiting else 'quiet'}" id="needs-you"><h2>Needs you</h2>{asks(parts["Needs you"], folder, folder.resolve().name, made)}</section>
{"".join(f'<section id="{i}"><h2>{e(n)}</h2>{c}</section>' for n, i, c in body)}
</main>
<footer>The words are the lead AI's. States, margins, pictures and “what those files say” are read by a program when the page is made. It cannot see whether a sentence is true.</footer>
<dialog aria-label="Enlarged picture"><form method="dialog"><span></span><button type="button" id="size">Larger</button><button>Close</button></form><div><img alt=""></div></dialog>
<script>{SCRIPT}</script>
</body>
</html>
"""
    return page, got["missing"]


def write(folder, kicad=True, bad=None):
    page, missing = build(folder, kicad, bad)
    file = Path(folder) / "REPORT.html"
    part = file.with_suffix(".html.part")
    part.write_text(page, encoding="utf-8")
    os.replace(part, file)
    return file, missing


STYLE = """
:root{color-scheme:light dark;--bg:#f6f6f4;--card:#fff;--ink:#191919;--dim:#5f5f5f;--line:#dededa;--link:#1757ac;--mark:#257de0;--other:#8f8f8a;--good:#0a7d1b;--tight:#8a5a00;--bad:#c22b2c;--goodbg:#e8f6ea;--tightbg:#fff3d6;--badbg:#fdeaea;--off:#ededea}
@media (prefers-color-scheme:dark){:root{--bg:#111;--card:#191919;--ink:#efefef;--dim:#a3a3a3;--line:#333;--link:#84b9f3;--mark:#338ced;--other:#7d7d7d;--good:#4fd063;--tight:#fbc04a;--bad:#ff8a8b;--goodbg:#12301a;--tightbg:#3a2c08;--badbg:#421a1b;--off:#2a2a2a}}
*{box-sizing:border-box}html{scroll-padding-top:3.5rem}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header,main,footer{max-width:1240px;margin:auto;padding:0 24px}
header{padding-top:32px}.over{margin:0;color:var(--dim)}h1{margin:0 0 8px;font-size:32px;line-height:1.2}
.short{max-width:75ch;font-size:17px;margin:0 0 20px}.meta,.note,footer,.dim,small{color:var(--dim)}.meta,.note{font-size:13px}
a{color:var(--link)}code{font:0.92em ui-monospace,Menlo,Consolas,monospace;overflow-wrap:anywhere}
.stepper{list-style:none;display:grid;grid-template-columns:repeat(var(--n),1fr);gap:6px;margin:0 0 12px;padding:0}
.stepper li{border-top:4px solid var(--c,var(--line));padding-top:6px;font-size:12px;line-height:1.25}.stepper i{color:var(--c,var(--dim));font-style:normal;font-weight:700;margin-right:4px}
.s-done{--c:var(--good);--b:var(--goodbg)}.s-in-work{--c:var(--link);--b:var(--off)}.s-needs-you{--c:var(--tight);--b:var(--tightbg)}.s-problem{--c:var(--bad);--b:var(--badbg)}.s-skipped,.s-not-started{--c:var(--dim);--b:var(--off)}
.stepper .s-skipped,.stepper .s-not-started{border-top-color:var(--line);color:var(--dim)}
.stepper [aria-current]{font-weight:700;color:var(--ink)}.stepper em{display:block;font-style:normal;color:var(--link)}
.stops{list-style:none;display:grid;grid-template-columns:repeat(3,1fr);gap:8px 20px;margin:0 0 12px;padding:0;font-size:13px}.stops li{border-left:4px solid var(--c);padding-left:10px}
.ask{border-top:1px solid var(--line);padding:12px 0}.ask:first-child{border-top:0;padding-top:0}.choices{display:grid;gap:2px;margin:6px 0}.choices label{display:flex;gap:8px;align-items:baseline;padding:4px 0;max-width:90ch;cursor:pointer}.choices em{font-style:normal;font-size:13px;color:var(--good);background:var(--goodbg);border-radius:4px;padding:1px 7px;margin-left:4px}
.own{display:block;max-width:90ch;font-size:13px;color:var(--dim)}.own[hidden]{display:none}textarea{display:block;width:100%;font:inherit;font-size:15px;color:var(--ink);background:var(--card);border:1px solid var(--other);border-radius:4px;padding:5px 8px;margin-top:2px;resize:vertical}
.act{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.act button{font:inherit;padding:6px 14px;border:1px solid var(--other);border-radius:6px;background:var(--card);color:var(--ink);cursor:pointer}.act .main{background:var(--link);border-color:var(--link);color:var(--card)}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
nav{position:sticky;top:0;z-index:2;background:var(--bg);border-block:1px solid var(--line);margin-top:16px;display:flex;gap:4px 20px;overflow-x:auto;padding:10px max(24px,calc((100vw - 1240px)/2 + 24px))}nav a{white-space:nowrap;text-decoration:none}nav a:hover{text-decoration:underline}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 20px;margin:20px 0}h2{font-size:19px;margin:0 0 10px}h3{font-size:16px;margin:30px 0 4px}
section p{margin:6px 0;max-width:90ch}section ul{margin:6px 0;padding-left:20px;max-width:90ch}
.needs{border:2px solid var(--tight);background:var(--tightbg)}.alert{border-color:var(--tight)}.alert.bad{border:2px solid var(--bad);background:var(--badbg)}
.wide{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th{text-align:left;font-size:13px;color:var(--dim);font-weight:600}th,td{padding:8px 14px 8px 0;border-bottom:1px solid var(--line);vertical-align:top}tbody tr:last-child td{border-bottom:0}
.steps td:nth-child(1),.steps td:nth-child(2){white-space:nowrap}.steps td:nth-child(3){min-width:220px}.steps td:nth-child(4){min-width:340px}
.says{margin-top:6px;font-size:13px;display:flex;flex-wrap:wrap;gap:4px 6px;align-items:center}
.pill,.flag{display:inline-block;border-radius:4px;padding:1px 7px;font-size:13px;color:var(--c);background:var(--b)}.pill i,.flag i{font-style:normal;font-weight:700;margin-right:5px}
.flag.good{--c:var(--good);--b:var(--goodbg)}.flag.tight{--c:var(--tight);--b:var(--tightbg)}.flag.bad{--c:var(--bad);--b:var(--badbg)}.flag.none{--c:var(--dim);--b:var(--off)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(108px,1fr));gap:12px 16px;margin:12px 0 18px}.tiles dt{font-size:13px;color:var(--dim)}.tiles dd{margin:0;font-size:18px;font-weight:600}
.gallery{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr))}.gallery.schematic{grid-template-columns:1fr}figure{margin:0;min-width:0}.view{margin:14px 0}.view iframe{display:block;width:100%;height:740px;border:1px solid var(--line);border-radius:6px}@media(max-width:920px){.view iframe{height:1200px}}@media print{.view{display:none}}figcaption{font-size:13px;color:var(--dim);margin-top:4px}
.cards{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr))}article{border:1px solid var(--line);border-radius:6px;padding:12px 16px}article h3{margin:0}article dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;margin:10px 0 0;font-size:13px}article dt{color:var(--dim)}article dd{margin:0}
.parts{font-size:13px}.parts td{overflow-wrap:anywhere;min-width:70px}.sim td{min-width:92px}.sim td:first-child{min-width:230px}.track{display:block;width:240px}.lane{fill:var(--off)}.track .out{fill:var(--bad);opacity:.35}.track line{stroke:var(--bad);stroke-width:2}.track circle{fill:var(--mark);stroke:var(--card);stroke-width:1.5}
.ran{font-size:14px}h4{font-size:15px;margin:20px 0 4px}details{margin:4px 0}summary{cursor:pointer;color:var(--link);width:max-content;max-width:100%}.cover td:first-child{min-width:150px;width:34%}.models td:nth-child(2){white-space:nowrap}.models td ul{margin:4px 0}
.warn{border-left:4px solid var(--tight);padding-left:10px}.heat td{min-width:84px}.heat td:first-child{min-width:190px}#heat-and-radio-noise .zoom img{max-height:620px}#heat-and-radio-noise .gallery,.sim+.gallery,.wide+.gallery{margin-top:20px}.chart{max-width:620px}.chart svg{display:block;width:100%}.chart text{font-size:12px;fill:var(--dim)}.chart path{fill:none;stroke-linejoin:round}.chart .grid{stroke:var(--line)}.chart .other{stroke:var(--other);stroke-width:1.5}.chart .first{stroke:var(--mark);stroke-width:2}.chart .cross{visibility:hidden;stroke:var(--dim)}.chart circle.cross{fill:var(--mark);stroke:var(--card);stroke-width:2}.chart.on .cross{visibility:visible}
.chart figcaption{display:flex;flex-wrap:wrap;gap:2px 16px;margin:0 0 6px;min-height:3.2em;align-content:start}.chart figcaption b{color:var(--ink);width:100%;font-size:14px}.chart output{margin-left:auto;color:var(--ink)}.key{display:inline-block;width:16px;height:0;border-top:2px solid var(--mark);vertical-align:middle;margin-right:5px}.key.other{border-color:var(--other);margin-left:10px}
.zoom{display:block;width:100%;padding:10px;background:#fff;border:1px solid var(--line);border-radius:6px;cursor:zoom-in}.zoom img{display:block;width:100%;max-height:340px;object-fit:contain}.schematic .zoom img{max-height:620px}[id^="more-"] .gallery.own{max-width:none}[id^="more-"] .zoom img{max-height:900px}.zoom.layer{background:#001023}dialog.layer div{background:#001023}
:focus-visible{outline:3px solid var(--link);outline-offset:2px}
dialog{width:96vw;height:94vh;max-width:none;max-height:none;padding:0;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}dialog[open]{display:flex;flex-direction:column}dialog::backdrop{background:#000a}
dialog form{display:flex;gap:8px;padding:8px 12px;align-items:center}dialog form span{flex:1}dialog button{font:inherit;padding:4px 14px}dialog div{flex:1;overflow:auto;background:#fff}dialog img{width:100%;height:100%;object-fit:contain;display:block}dialog img.big{width:300%;height:auto}
.blocks{margin:14px 0}.blocks figcaption{display:flex;flex-wrap:wrap;gap:4px 20px;margin-top:10px}.blocks figcaption span{display:flex;gap:8px;align-items:center}pre{font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;background:var(--off);border-radius:6px;padding:10px 14px;margin:10px 0}
.flow{display:block;height:auto;max-width:100%}.flow path{fill:none;stroke:var(--c);stroke-width:1.75}.flow polygon{fill:var(--c)}.flow .power{--c:var(--ink);stroke-width:3.5}.flow .signal{--c:var(--mark)}.flow .control{--c:var(--dim)}.flow path.control{stroke-dasharray:5 4}
.flow .box{fill:var(--off);stroke:var(--other)}.flow .outside{fill:var(--card);stroke:var(--other)}.flow .back{fill:var(--card)}.flow .rim{fill:none;stroke:var(--good);stroke-width:1.5}.flow text{fill:var(--ink);font-size:12.5px;text-anchor:middle}.flow .name{font-size:14px;font-weight:600}.flow .on{fill:var(--dim)}
footer{font-size:13px;padding-bottom:40px}
@media (max-width:900px){.stepper{grid-template-columns:1fr 1fr}.stops{grid-template-columns:1fr}}
@media print{:root{color-scheme:light}nav,dialog,.act,.own{display:none}body{background:#fff}section{break-inside:auto;border-color:#bbb}tr,figure{break-inside:avoid}.flow{min-width:0!important}}
"""
SCRIPT = """
const d=document.querySelector('dialog'),big=d.querySelector('img'),size=document.getElementById('size');
function set(on){big.classList.toggle('big',on);size.textContent=on?'Fit':'Larger'}
document.querySelectorAll('.zoom').forEach(b=>b.addEventListener('click',()=>{const i=b.querySelector('img');big.src=i.src;big.alt=i.alt;d.classList.toggle('layer',b.classList.contains('layer'));d.querySelector('span').textContent=i.alt;set(false);d.showModal()}));
size.addEventListener('click',()=>set(!big.classList.contains('big')));big.addEventListener('click',()=>set(!big.classList.contains('big')));
document.querySelectorAll('.chart').forEach(f=>{const s=f.querySelector('svg'),p=JSON.parse(s.dataset.spots),l=s.querySelector('line.cross'),c=s.querySelector('circle.cross'),o=f.querySelector('output');
s.addEventListener('pointermove',ev=>{const r=s.getBoundingClientRect(),x=(ev.clientX-r.left)*616/r.width;const n=p.reduce((a,b)=>Math.abs(b[0]-x)<Math.abs(a[0]-x)?b:a);l.setAttribute('x1',n[0]);l.setAttribute('x2',n[0]);c.setAttribute('cx',n[0]);c.setAttribute('cy',n[1]);o.textContent=n[2];f.classList.add('on')});
s.addEventListener('pointerleave',()=>{f.classList.remove('on');o.textContent=''})});
const plays=document.querySelectorAll('.play iframe');
if(plays.length){const see=new IntersectionObserver(all=>all.forEach(x=>{const f=x.target;if(x.isIntersecting&&!f.srcdoc)f.srcdoc=f.dataset.page;else if(!x.isIntersecting&&f.srcdoc)f.removeAttribute('srcdoc')}),{rootMargin:'200px'});plays.forEach(f=>see.observe(f))}
const form=document.getElementById('answers');
if(form){const asks=[...form.querySelectorAll('.ask')],said=document.getElementById('said'),box=document.getElementById('text'),out=box.querySelector('textarea'),rest=document.getElementById('rest');
const chosen=a=>a.querySelector('input:checked'),own=a=>a.querySelector('textarea').value.trim(),given=a=>chosen(a)||own(a);
function answers(){const lines=['Answers from the design report of '+form.dataset.project+' (page made '+form.dataset.made+')'];
asks.forEach((a,i)=>{const c=chosen(a),w=own(a).replace(/\\n/g,'\\n   '),k=a.dataset.kind;if(k==='to-do'&&!w)return;
lines.push('',(i+1)+'. '+(k==='approval'?'Approval: ':'')+a.dataset.title);if(a.dataset.files)a.dataset.files.split('\\n').forEach(f=>lines.push('   File: '+f));
if(c)lines.push('   Answer: '+c.value+('suggested' in c.dataset?' (as suggested)':''));if(w)lines.push((c||k!=='question'?'   Remark: ':'   Answer: ')+w);
if(k!=='to-do'&&!c&&(k==='approval'||!w))lines.push('   No answer yet.')});return lines.join('\\n')}
if(rest)rest.addEventListener('click',()=>{let n=0;asks.forEach(a=>{const s=a.querySelector('[data-suggested]');if(s&&!given(a)){s.checked=true;n++}});changed();said.textContent=n?n+(n>1?' suggestions':' suggestion')+' chosen. Look at them, then copy.':'Nothing was open that has a suggestion.'});
function changed(){said.textContent=box.hidden?'':'Changed since you copied. Copy again.';if(!box.hidden)out.value=answers()}
form.addEventListener('input',ev=>{if(ev.target!==out)changed()});form.addEventListener('submit',ev=>ev.preventDefault());form.addEventListener('reset',()=>{box.hidden=true;said.textContent=''});
document.getElementById('copy').addEventListener('click',async()=>{if(!asks.some(given)){said.textContent='Nothing is answered yet.';return}
out.value=answers();box.hidden=false;out.select();let ok=false;try{await navigator.clipboard.writeText(out.value);ok=true}catch(x){try{ok=document.execCommand('copy')}catch(y){}}
said.textContent=ok?'Copied. Now paste it into the chat.':'Your browser did not allow copying. Copy the text below yourself.'})}
"""
