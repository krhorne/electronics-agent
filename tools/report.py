"""The report on which a person follows a design: what is done, on what evidence, what was decided and why, and what needs them.

    python -m tools.report new PROJECT_FOLDER       on the project's first day: makes REPORT.md and REPORT.html with every step still open, prints the process
                                                    and what is not on this computer, for the first message to the user
    python -m tools.report process PROJECT_FOLDER   prints the process for the user: the steps, the three stops, and where the project is
    python -m tools.report update [PROJECT_FOLDER]  after every step: sets the symbols and the progress line, makes REPORT.html, lists what is wrong
    python -m tools.report check [PROJECT_FOLDER]   the same without REPORT.html

Without a folder, `update` and `check` take every project. Both end with 1 if anything is wrong. The agent writes REPORT.md (AGENTS.md, "Reporting");
the user reads REPORT.html, which adds the schematic, the board and the simulation results (report_html.py). The check finds a project without a report,
a report that is older than the project's files, steps without evidence, links to nothing, a check that failed behind a step called done or was made for
another board file, values that break their limit, and order files without a board review. It cannot see whether a sentence is true.

Under "Needs you" each item of the list is one thing for the user, and REPORT.html gives each a field for the answer:

    - **How long is the fan's cable at most?** It decides about the protection of the plug.
      - below 3 m (suggested)
      - 3 to 10 m
    - **Approval: plan r2.** The [plan](planning/plan-r2.md). The largest risk is ...

Choices belong to an item with a question mark; under any other item they are a plain list. "I approve" and "Change this first" come by themselves.
The user copies the answers from the page into the chat. Only there they count.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

PROJECTS = Path(__file__).resolve().parents[1] / "projects"
STEPS = ("Requirements", "Parts and calculations", "Simulation", "Plan review", "Plan approved", "Schematic", "Board", "Board checks", "Board review", "Program", "Order files", "Built and measured")
OPTIONAL = ("Program",)                                                         # may be missing in reports begun before it
STATES = {"done": "✅", "in work": "🔧", "needs you": "🙋", "problem": "❌", "not started": "⬜", "skipped": "⏭️"}
TABLES = {"Steps": ["Step", "State", "Result", "Evidence"],
          "Numbers": ["Requirement", "Needed", "Calculated", "Simulated", "Measured", "Evidence"],
          "Decisions": ["Date", "Decision", "Why", "Also considered", "Decided by"]}
HEAT = "Heat and radio noise"                                                  # may be missing in reports begun before it
HEAT_HEAD, ESTIMATES = ["Estimate", "State", "Result", "Evidence"], ("Heat", "Radio noise")
LISTS = ("Needs you", "How it works", "Risks", "Changes")
# What the user does at each stop, and what waits for it. A stop is over when its step is done or skipped.
STOPS = {"Requirements": ("you answer my questions", "No parts are chosen before that."),
         "Plan approved": ("you approve the plan, or say what to change", "Nothing is drawn before that."),
         "Order files": ("you decide about the order, and place it yourself", "The AI never orders, uploads or pays.")}
PHASES = (("Requirements", ("Requirements",)), ("Parts, calculations, simulation", ("Parts and calculations", "Simulation")), ("A second engineer reviews the plan", ("Plan review", "Plan approved")),
          ("Schematic, board, checks, board review, program, order files", ("Schematic", "Board", "Board checks", "Board review", "Program", "Order files")), ("First switch-on, measured together", ("Built and measured",)))
UNWRITTEN = "(how the circuit works, part by part, from its input to its output)"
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

## How it works

{UNWRITTEN}

## Steps

{table(TABLES["Steps"], [[s, "not started", "", ""] for s in STEPS])}

## {HEAT}

{table(HEAT_HEAD, [[n, "not started", "", ""] for n in ESTIMATES])}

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


def words(text):
    """The text of one line without its Markdown."""
    return re.sub(r"\*\*|`", "", re.sub(r"!?\[([^\]]*)\]\([^)\s]*\)", r"\1", text.replace("\\|", "|"))).strip()


def asked(body):
    """What stands under "Needs you", in order: a text (str), or a dict for each item of the list."""
    found, item, gap = [], None, False
    for line in re.sub(r"<!--.*?-->", "", body, flags=re.S).splitlines():
        top, sub = re.match(r"(?:[-*]|\d+[.)]) +(.*)", line), re.match(r"\s+[-*] +(.*)", line)
        if not line.strip():
            gap = True
            if found and isinstance(found[-1], str):
                found[-1] += "\n"
            continue
        if top:
            item = {"text": top[1].strip(), "below": []}
            found.append(item)
        elif item and sub:
            item["below"].append(sub[1].strip())
        elif item and (line[0].isspace() or not gap):
            if item["below"]:
                item["below"][-1] += " " + line.strip()
            else:
                item["text"] += " " + line.strip()
        else:
            item = None
            if found and isinstance(found[-1], str):
                found[-1] += "\n" + line
            else:
                found.append(line)
        gap = False
    for i in found:
        if isinstance(i, dict):
            approval, bold = re.match(r"\*\*Approval:\s*(.+?)\.?\*\*", i["text"], re.I), re.match(r"\*\*(.+?)\*\*", i["text"])
            question = not approval and "?" in words(i["text"])
            i["kind"] = "approval" if approval else "nothing" if re.match(r"\W*nothing\b", i["text"], re.I) else "question" if question else "to do"
            i["title"] = words(approval[1]) if approval else words(bold[1]).rstrip(" ,:") if bold and ("?" in bold[1] or not question) else words(i["text"])
            i["choices"] = [(re.sub(r"\s*\(suggested\)\s*$", "", b, flags=re.I), bool(re.search(r"\(suggested\)\s*$", b, re.I))) for b in i["below"]] if i["kind"] == "question" else []
    return found


def faults(body, states, folder):
    """What is wrong with the questions to the user."""
    bad, items = [], [i for i in asked(body) if isinstance(i, dict)]
    for i in items:
        name, choices = i["title"][:60], [words(c) for c, _ in i["choices"]]
        if len(choices) == 1:
            bad.append(f"Needs you: {name}: one choice is none; give two or more, or leave it out")
        if len(set(choices)) != len(choices):
            bad.append(f"Needs you: {name}: the same choice twice")
        if sum(s for _, s in i["choices"]) > 1:
            bad.append(f"Needs you: {name}: more than one choice is marked as suggested")
        if i["kind"] == "approval" and (not (files := links(i["text"])) or any((folder / unquote(l)).is_dir() for l in files)):
            bad.append(f"Needs you: the approval of {name} must link the files to approve, not a folder: the answer names their fingerprints")
    if states["Plan approved"] == "needs you" and not any(i["kind"] == "approval" for i in items):
        bad.append('Plan approved: waits for the user, but no item under "Needs you" begins with **Approval: ...**')
    return bad


def estimates(text):
    """The rows of "Heat and radio noise": {name: (state, result, evidence)}"""
    return {r[0]: (state(r[1]), r[2], r[3]) for r in rows(sections(text).get(HEAT, ""))[1] if len(r) == len(HEAT_HEAD)}


def unproven(text, states):
    """What is wrong with the section on heat and radio noise."""
    if HEAT not in sections(text):
        return []
    got, body = rows(sections(text)[HEAT])
    if got != [HEAT_HEAD] or [r[0] for r in body] != list(ESTIMATES) or any(len(r) != len(HEAT_HEAD) for r in body):
        return [f"{HEAT}: must be a table with the columns {', '.join(HEAT_HEAD)} and the rows {', '.join(ESTIMATES)}"]
    bad = []
    for name, (s, result, evidence) in estimates(text).items():
        if s is None:
            bad.append(f"{HEAT}: {name}: unknown state; use {', '.join(STATES)}")
        if s not in (None, "not started") and not result:
            bad.append(f"{HEAT}: {name}: {s}, but no result or reason is given")
        if s == "done" and not links(evidence):
            bad.append(f"{HEAT}: {name}: done, but no file is linked as evidence")
        if s not in (None, "done", "skipped") and states["Order files"] in ("in work", "needs you", "done"):
            bad.append(f"{HEAT}: {name}: {s}, but the order files are {states['Order files']}. Run it first, or write \"skipped\" and why it is not needed")
    return bad


def place(states):
    """(the step where the project is, True if the user is asked at a stop there); (None, False) when all are finished."""
    here = next((s for s in STEPS if states.get(s) not in ("done", "skipped") and (s in states or s not in OPTIONAL)), None)
    return here, here in STOPS and states[here] == "needs you"


def process(folder):
    """The process as the user is told it, with the place where the project is."""
    text = (folder / "REPORT.md").read_text(encoding="utf-8")
    here, waits = place({r[0]: state(r[1]) for r in rows(sections(text).get("Steps", ""))[1] if len(r) == 4})
    lines = []
    for n, (name, steps) in enumerate(PHASES, 1):
        lines.append((f" {n}. {name}", here in steps and not waits))
        lines += [(f"    STOP: {STOPS[s][0]}", here == s and waits) for s in steps if s in STOPS]
    wide = max(len(l) for l, _ in lines)
    out = [l.ljust(wide) + "  <- we are here" if mark else l for l, mark in lines]
    return "\n".join(["How we'll work. I stop three times and wait for you:", *out, "", *([] if here else ["All steps are finished."]), f"You can follow it, and answer my questions, in {(folder / 'REPORT.html').as_posix()}"])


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
    if [r[0] for r in data["Steps"]] not in (list(STEPS), [s for s in STEPS if s not in OPTIONAL]):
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
    if UNWRITTEN in parts["How it works"] and states["Schematic"] == "done":
        bad.append("How it works: not written yet, but the schematic is done")
    waiting = [s for s, v in states.items() if v == "needs you"]
    if waiting and re.fullmatch(r"\s*(-\s*nothing[^\n]*)?\s*", parts["Needs you"], re.I):
        bad.append(f"Needs you: empty, but {', '.join(waiting)} waits for the user")
    bad += faults(parts["Needs you"], states, folder)
    bad += unproven(text, states)
    if states["Order files"] == "done" and states["Board review"] != "done":
        bad.append("Order files: done, but the board was not reviewed")
    program = states.get("Program")
    if program == "done" and "Program" not in parts:
        bad.append('Program: done, but there is no section "## Program" that says how to load it, how it was tested and what never ran on the real processor')
    if program not in (None, "done", "skipped") and states["Order files"] in ("needs you", "done") and not re.search(r"program is not finished", parts["Risks"] + parts["Needs you"], re.I):
        bad.append(f"Program: {program}, but the order files are {states['Order files']}. Finish it first, because it can show that the board needs a change, or tell the user under Risks or Needs you: \"The program is not finished\" and what that can mean for the board")
    for r in data["Numbers"]:
        if not all(r[:5]):
            bad.append(f"Numbers: {r[0] or 'a row'} has an empty cell; write \"not yet\" where there is no value")
        elif any(not re.match(r"not |none|-$|–$", c, re.I) for c in r[2:5]) and not links(r[5]):
            bad.append(f"Numbers: {r[0]} has a value, but no file is linked as evidence")
    bad += [f"Decisions: {r[1][:50] or 'a row'} has an empty cell" for r in data["Decisions"] if not all(r)]
    bad += [f"link to nothing: {l}" for l in dict.fromkeys(links(text)) if not (folder / l).exists()]
    from . import report_html
    return bad + report_html.problems(text, folder)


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


def behind(folder):
    """Files of the project that changed after REPORT.md did, by Git. Ideas have their own pages; without Git nothing can be said."""
    def git(*args):
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, encoding="utf-8", timeout=30)
        return [x for x in done.stdout.split("\0") if x] if done.returncode == 0 else []
    own = lambda names: [n for n in names if n not in ("REPORT.md", "REPORT.html") and not n.startswith("ideas/") and not n.endswith(".DS_Store")]  # noqa: E731
    try:
        changed = git("ls-files", "-z", "--modified", "--others", "--exclude-standard")
        staged = git("diff", "--cached", "--name-only", "--relative", "-z")
        last, when = ("".join(git("log", "-1", "--format=%H %ct", "--", "REPORT.md")).split() + ["", "0"])[:2]
        page = folder / "REPORT.md"
        files = own(dict.fromkeys(changed + staged))
        if not last or "REPORT.md" in changed + staged:                                       # the page is being changed too: which was written last?
            return [n for n in files if (folder / n).is_file() and (folder / n).stat().st_mtime > page.stat().st_mtime]
        files = [n for n in files if (folder / n).is_file() and (folder / n).stat().st_mtime >= int(when) + 1]      # changed before the report was committed: it could be known
        return list(dict.fromkeys(files + own(git("diff", "--name-only", "--relative", "-z", last, "HEAD", "--", "."))))
    except (OSError, subprocess.SubprocessError):
        return []


def late(folder):
    files = behind(folder)
    return [f"REPORT.md is older than {len(files)} file{'s' * (len(files) > 1)} of the project: {', '.join(files[:4])}{', ...' * (len(files) > 4)}"] if files else []


def main(argv=None):
    a = argparse.ArgumentParser(prog="python -m tools.report", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("what", choices=("new", "process", "update", "check"))
    a.add_argument("project", nargs="?", help="the project's folder; without it, every project")
    a.add_argument("--without-kicad", action="store_true", help="update: leave out the schematic, the board and the parts")
    a = a.parse_args(argv)
    if a.what in ("new", "process") and not a.project:
        print(f"{a.what} needs the project's folder")
        return 1
    if a.what == "process":
        if not (Path(a.project) / "REPORT.md").is_file():
            print(f"{a.project}: has no report; start it with: python -m tools.report new {a.project}")
            return 1
        print(process(Path(a.project)))
        return 0
    if a.what == "new":
        page = Path(a.project) / "REPORT.md"
        if page.exists():
            print(f"{page} exists already; nothing was changed")
            return 1
        page.write_text(finished(template(Path(a.project).resolve().name)), encoding="utf-8")
        from . import report_html
        made, _ = report_html.write(page.parent, not a.without_kicad, [])
        print(f"made {page} and {made}\n\nTell the user all of this before anything else:\n\n{process(page.parent)}\n")
        if a.without_kicad:
            print("Then list what is not on this computer: python3 -m tools.ready")
        else:
            from . import ready
            print(ready.lacking(*ready.findings()))
        return 0
    folders = [Path(a.project)] if a.project else sorted(p for p in PROJECTS.iterdir() if p.is_dir() and not p.name.startswith("."))
    return max([one(folder, a.what == "update", not a.without_kicad) for folder in folders], default=0)


def one(folder, make, kicad):
    page = folder / "REPORT.md"
    if not page.is_file():
        print(f"{folder}: has no report; start it with: python -m tools.report new {folder}")
        return 1
    text = page.read_text(encoding="utf-8")
    bad = late(folder) + problems(text, folder)
    better = finished(text)
    if better != text:
        page.write_text(better, encoding="utf-8")
    if HEAT not in sections(text):
        print(f'{page}: says nothing about heat and radio noise yet; add the section "## {HEAT}" (AGENTS.md, "Reporting")')
    if any(r[:1] == ["Board review"] for r in rows(sections(text).get("Steps", ""))[1]) and not any(r[:1] == ["Program"] for r in rows(sections(text)["Steps"])[1]):
        print(f'{page}: has no step "Program" yet; add its row after "Board review", as "skipped" if the board has no processor')
    how = sections(text).get("How it works", "")
    if UNWRITTEN not in how and not re.search(r"```\s*mermaid|!\[", how):
        print(f'{page}: "How it works" has no block diagram yet; add one (AGENTS.md, "Reporting")')
    print("\n".join(bad) if bad else f"{page}: complete, and every link leads to a file")
    if make:
        from . import report_html
        try:
            made, missing = report_html.write(folder, kicad, bad)
            print("\n".join([f"made {made}", *missing]))
        except ValueError as exc:
            print(f"REPORT.html was not made: {exc}")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
