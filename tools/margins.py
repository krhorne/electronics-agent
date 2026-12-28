"""Values of an estimate against their limits, in a form that the project's report can show: temperatures of parts, decibels of radio noise.

    from tools import margins
    margins.write("planning/thermal-r1/heat.json", "°C", solver="tools.thermal",
                  {"U1, chip": (125, {"normal": [103, 112], "fan blocked": [112, 123]}), "Air in the case": (65, {"normal": 60, "fan blocked": 61})},
                  case="closed plastic box, 70 x 52 x 32 mm inside", files=["board_r1/x.kicad_pcb"], note="Room 50 °C. The heat of U1 is an estimate.")

Each value is a number, or the lowest and highest one. The limit is the highest value allowed, or None if there is none. For radio noise give the decibels over the
limit (minus is good) and the limit 0. `case`, for temperatures: the case that was calculated, or "open air" for the board without one. The report warns that
another case, or a case at all, needs a new study. `solver`: what calculated the values, "tools.thermal", "tools.emi" or the name and version of another program; the report says it. `files`: the board, and the case if there is one, for which it was calculated. The report shows when a newer one is linked.
Link the file in the row "Heat" or "Radio noise" of the report.
"""
from datetime import date
import hashlib
import json
import math
from pathlib import Path

OPEN = "open air"
LITTLE = {"°C": 5, "dB": 10}                   # less room than this is marked. dB: the estimate itself is ±10 dB at best


def ends(value):
    return (min(value), max(value)) if isinstance(value, (list, tuple)) else (value, value)


def room(row):
    """What is left to the limit in the worst situation; None without a limit."""
    return None if row["limit"] is None else row["limit"] - max(ends(v)[1] for v in row["values"].values())


def faults(data):
    """What is wrong with the form of such a file."""
    if not isinstance(data, dict) or data.get("type") != "margins":
        return ["is not written by tools.margins"]
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)  # noqa: E731
    bad, rows = [], data.get("rows")
    if data.get("unit") not in LITTLE:
        bad.append(f"unit {data.get('unit')!r}; use {' or '.join(LITTLE)}")
    if data.get("unit") == "°C" and (not isinstance(data.get("case"), str) or not data["case"].strip()):
        bad.append(f'does not say for which case it was calculated; give case="{OPEN}" or describe the case')
    if not isinstance(rows, list) or not rows:
        return [*bad, "has no values"]
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not r["name"].strip() or not isinstance(r.get("values"), dict) or not r["values"]:
            bad.append("has a row without a name or without values")
            continue
        if not all(number(v) or (isinstance(v, (list, tuple)) and len(v) == 2 and all(map(number, v))) for v in r["values"].values()):
            bad.append(f"{r['name']}: a value that is no number and no pair of numbers")
        if "limit" not in r or not (r["limit"] is None or number(r["limit"])):
            bad.append(f"{r['name']}: the limit is no number")
    return bad


def write(path, unit, rows, files=(), note="", case=None, solver=""):
    if not str(solver).strip():
        raise ValueError('say what calculated the values: solver="tools.thermal", "tools.emi" or the name and version of another program')
    path = Path(path)
    data = {"type": "margins", "solver": solver, "date": date.today().isoformat(), "unit": unit, "case": case, "note": note, "files": [{"path": Path(f).name, "sha256": hashlib.sha256(Path(f).read_bytes()).hexdigest()} for f in files],
            "rows": [{"name": name, "limit": limit, "values": values} for name, (limit, values) in rows.items()]}
    bad = faults(data)
    if bad:
        raise ValueError("; ".join(bad))
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
