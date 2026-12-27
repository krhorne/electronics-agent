"""REPORT.md, the one page on which a person can follow a design: what is done, on what evidence, what was decided and why, and what needs them.

    python -m tools.report new PROJECT_FOLDER       makes PROJECT_FOLDER/REPORT.md with every step still open
    python -m tools.report check PROJECT_FOLDER     sets the symbols and the progress line, then lists what is wrong; ends with 1 if anything is

The agent writes the page, after every step (AGENTS.md, "Reporting"). The check reads only the page and the files it links to. It finds steps without
evidence, links to nothing, a check that failed behind a step called done, and order files without a board review. It cannot see whether a sentence is true.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys

STEPS = ("Requirements", "Parts and calculations", "Simulation", "Plan review", "Plan approved", "Schematic", "Board", "Board checks", "Board review", "Order files", "Built and measured")
STATES = {"done": "✅", "in work": "🔧", "needs you": "🙋", "problem": "❌", "not started": "⬜", "skipped": "⏭️"}
TABLES = {"Steps": ["Step", "State", "Result", "Evidence"],
          "Numbers": ["Requirement", "Needed", "Calculated", "Simulated", "Measured", "Evidence"],
          "Decisions": ["Date", "Decision", "Why", "Also considered", "Decided by"]}
LISTS = ("Needs you", "Risks", "Changes")
START, END = "<!-- progress: written by tools.report -->", "<!-- end of progress -->"


def template(name):
    table = lambda head, rows: "\n".join("| " + " | ".join(r) + " |" for r in [head, ["---"] * len(head), *rows])  # noqa: E731
    return f"""# Report: {name}

**In short:** (what this is, where it stands and what comes next, in two or three sentences)

{START}
{END}

What is official is in [CURRENT.md](CURRENT.md).

## Needs you

- Nothing yet.

## Steps

{table(TABLES["Steps"], [[s, "not started", "", ""] for s in STEPS])}

## Numbers

Every requirement with a number. "Measured" stays "not yet" until a real board was measured.

{table(TABLES["Numbers"], [])}

## Decisions

{table(TABLES["Decisions"], [])}

## Risks

- None written down yet.

## Changes

- {date.today()}: report started.
"""


def sections(text):
    return {m[1].strip(): m[2] for m in re.finditer(r"^## (.+?)\n(.*?)(?=^## |\Z)", text, re.M | re.S)}


def rows(body):
    """The cells of a table, without its head and its line of dashes. `\\|` is a bar inside a cell."""
    found = [[c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]] for line in body.splitlines() if line.strip().startswith("|")]
    return found[:1], [r for r in found[1:] if not all(re.fullmatch(r":?-+:?", c) for c in r)]


def state(cell):
    """The word of a state, with or without its symbol; None if it is none of them."""
    word = re.sub(r"^[^a-z]+", "", cell.lower()).strip()
    return word if word in STATES else None


def links(cell):
    return [l.split("#")[0] for l in re.findall(r"\]\(([^)\s]+)\)", cell) if not re.match(r"https?:|#", l)]


def failed(file):
    """Does this report of a tool say itself that it did not pass?"""
    if file.suffix != ".json":
        return False
    try:
        d = json.loads(file.read_text(encoding="utf-8-sig"))
    except ValueError:
        return True
    return isinstance(d, dict) and d.get("passed") is False


def problems(text, folder):
    bad, parts = [], sections(text)
    for name in (*TABLES, *LISTS):
        if name not in parts:
            bad.append(f"section missing: {name}")
    if bad:
        return bad
    if "(what this is" in text:
        bad.append("In short: not written yet")
    data = {}
    for name, head in TABLES.items():
        got, data[name] = rows(parts[name])
        if got != [head]:
            bad.append(f"{name}: the columns must be {', '.join(head)}")
        bad += [f"{name}: a row with {len(r)} cells instead of {len(head)}: {' | '.join(r)[:60]}" for r in data[name] if len(r) != len(head)]
    if bad:
        return bad
    if [r[0] for r in data["Steps"]] != list(STEPS):
        return [f"Steps: must be, in this order: {', '.join(STEPS)}"]
    states = {}
    for step, cell, result, evidence in data["Steps"]:
        states[step] = s = state(cell)
        if s is None:
            bad.append(f"{step}: state {cell!r}; use {', '.join(STATES)}")
        if s not in (None, "not started") and not result:
            bad.append(f"{step}: {s}, but no result or reason is given")
        if s == "done" and not links(evidence):
            bad.append(f"{step}: done, but no file is linked as evidence")
        if s == "done":
            bad += [f"{step}: done, but {l} says that it did not pass" for l in links(evidence) if (folder / l).is_file() and failed(folder / l)]
    waiting = [s for s, v in states.items() if v == "needs you"]
    if waiting and re.fullmatch(r"\s*(-\s*nothing[^\n]*)?\s*", parts["Needs you"], re.I):
        bad.append(f"Needs you: empty, but {', '.join(waiting)} waits for the user")
    if states["Order files"] == "done" and states["Board review"] != "done":
        bad.append("Order files: done, but the board was not reviewed")
    for r in data["Numbers"]:
        if not all(r[:5]):
            bad.append(f"Numbers: {r[0] or 'a row'} has an empty cell; write \"not yet\" where there is no value")
        elif any(not re.match(r"not |none|-$|–$", c, re.I) for c in r[2:5]) and not links(r[5]):
            bad.append(f"Numbers: {r[0]} has a value, but no file is linked as evidence")
    bad += [f"Decisions: {r[1][:50] or 'a row'} has an empty cell" for r in data["Decisions"] if not all(r)]
    bad += [f"link to nothing: {l}" for l in dict.fromkeys(links(text)) if not (folder / l).exists()]
    return bad


def finished(text):
    """The page with a symbol before each state and a new progress line. Changes nothing else."""
    body = sections(text).get("Steps", "")
    if START not in text or END not in text:
        return text
    states = {r[0]: state(r[1]) for r in rows(body)[1] if len(r) == 4}
    new = body
    for step, s in states.items():
        if s:
            new = re.sub(rf"(?m)^(\|\s*{re.escape(step)}\s*\|)[^|]*\|", lambda m: f"{m[1]} {STATES[s]} {s} |", new)
    done = sum(s in ("done", "skipped") for s in states.values())
    skipped = sum(s == "skipped" for s in states.values())
    after = next((k for k, s in states.items() if s not in ("done", "skipped")), None)
    line = f"**Progress:** {''.join(STATES.get(s, '❔') for s in states.values())} {done - skipped} of {len(states)} steps done" + (f", {skipped} skipped" if skipped else "") + (f". Next: **{after}**." if after else ".")
    text = text.replace(body, new)
    return text[:text.index(START) + len(START)] + "\n" + line + "\n" + text[text.index(END):]


def main(argv=None):
    a = argparse.ArgumentParser(prog="python -m tools.report", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("what", choices=("new", "check"))
    a.add_argument("project")
    a = a.parse_args(argv)
    folder = Path(a.project)
    page = folder / "REPORT.md"
    if a.what == "new":
        if page.exists():
            print(f"{page} exists already; nothing was changed")
            return 1
        page.write_text(finished(template(folder.resolve().name)), encoding="utf-8")
        print(f"made {page}")
        return 0
    text = page.read_text(encoding="utf-8")
    bad = problems(text, folder)
    better = finished(text)
    if better != text:
        page.write_text(better, encoding="utf-8")
    print("\n".join(bad) if bad else f"{page}: complete, and every link leads to a file")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
