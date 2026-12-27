"""Route a board: Freerouting first, our own router (negotiate.cpp) when Freerouting's board does not pass.

    python -m tools.routing.auto BOARD.kicad_pcb NEW_FOLDER [--rules rules.json] [--check "python check.py {board}"]

BOARD is placed, has its net classes and rules (.kicad_pro, .kicad_dru) beside it, and already carries the copper an engineer decides: measuring
path, power, clocks (docs/engineering-standards.md, "Routing"). That copper is locked. BOARD itself is never changed.

1. On a board with a ground layer our router sets the ground vias of the surface parts. Freerouting leaves them out and uses the pour instead.
2. Freerouting routes the rest. Our router adds the vias that tie the ground areas together.
3. If that board does not pass, our router routes the rest from the same start.

A result passes with no open connection, no KiCad finding that the start board did not have (all severities, with schematic parity), no track on a
ground layer, and --check ending with 0. NEW_FOLDER/report.json says which router made the board and what each attempt lacked; the board is in
NEW_FOLDER/routed. Ends with 1 when nothing passed. Passing is not a review: pcb-review comes after it.

rules.json, all optional
  {"planes": ["In1.Cu"],                       ground layers without tracks; default In1.Cu with four layers, none with two
   "layers": {"Analog": ["F.Cu"]},             net class: the only layers it may use
   "apart": [["Digital", "Analog", 1.5]]}      two net classes and the distance between them in mm. Freerouting keeps it, our router tries to
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

from tools.kicad_cli import KiCad, host

ROOT = Path(__file__).resolve().parents[2]
WORKER = Path(__file__).with_name("auto_worker.py")
HOME = ROOT / "build/tools/freerouting-2.5.0"
OFFLINE = '(version 1)(allow default)(deny network*)(deny file-write* (subpath "/Users"))(allow file-write* (subpath "{}"))'
SECONDS, HEAP = 300, "1500m"                                                  # for each router; the largest runs so far took 2 minutes and 0.8 GB


def freerouting():
    """The command that starts Freerouting 2.5.0, or None. Only this version was tried; ask the user before installing it (AGENTS.md)."""
    mac = HOME / "freerouting.app/Contents/MacOS/freerouting"
    if sys.platform == "darwin" and mac.is_file():
        return [str(mac)]
    java, jar = ROOT / "build/tools/jdk-25.0.5+8-jre/bin/java.exe", HOME / "freerouting-2.5.0.jar"
    if os.name == "nt" and java.is_file() and jar.is_file():
        return [str(java), "-jar", str(jar)]
    return None


def with_rules(text, rules):
    """KiCad's export with the rules it leaves out: layers for each net class, distances between classes, and no tracks on the ground layers."""
    head, net = text[:text.index("(network")], text[text.index("(network"):]
    copper = re.findall(r"\(layer (\S+)\s+\(type \w+\)", head)
    if not set(rules["planes"]) < set(copper):
        raise ValueError(f"ground layers {rules['planes']} are not among {copper}")
    free, parts = [l for l in copper if l not in rules["planes"]], []
    for part in re.split(r"(?=\n    \(class )", net):
        name = re.match(r'\n    \(class ("[^"]+"|\S+)', part)
        if name:
            may = [l for l in rules["layers"].get(name[1].strip('"'), free) if l in free]
            if not may or part.count("(circuit") != 1:
                raise ValueError(f"net class {name[1]}: no layer left, or an export of an unknown form")
            part = part.replace("(circuit", f"(circuit\n        (use_layer {' '.join(may)})")
        parts.append(part)
    net, end = "".join(parts), "\n  )\n  (wiring"
    if net.count(end) != 1:
        raise ValueError("an export of an unknown form")
    pairs = "".join(f"\n    (class_class\n      (classes {a} {b})\n      (rule\n        (clearance {round(gap * 1000)})\n      )\n    )" for a, b, gap in rules["apart"])
    return head + net.replace(end, pairs + end)


def findings(report):
    """Every finding of KiCad as (kind, text, places), so that those of the start board can be told from new ones."""
    return Counter((v["type"], v["description"], json.dumps(sorted((i["description"], i["pos"]["x"], i["pos"]["y"]) for i in v["items"])))
                   for part in ("violations", "schematic_parity") for v in report[part])


def verdict(start, report, plane_tracks, check):
    """What keeps a routed board from passing; empty when it passes."""
    new, bad = findings(report) - findings(start), []
    if report["unconnected_items"]:
        bad.append(f"{len(report['unconnected_items'])} open connections")
    bad += [f"{n} x {kind}" for kind, n in sorted(Counter(k for k, _, _ in new.elements()).items())]
    if plane_tracks:
        bad.append(f"{plane_tracks} tracks on a ground layer")
    if check not in (None, 0):
        bad.append(f"the board's own check ended with {check}")
    return bad


def choose(attempts):
    """The first attempt that passes; else the one with the fewest open connections, then the fewest findings."""
    done = [a for a in attempts if a["board"]]
    return next((a for a in done if not a["lacks"]), None) or min(done, key=lambda a: (a["open"], a["findings"]), default=None)


class Route:
    def __init__(self, board, out, rules, check):
        self.board, self.out, self.check = Path(board).resolve(strict=True), Path(out).resolve(), check
        if self.out.exists():
            raise ValueError("Give a new folder; a routed board is never overwritten")
        self.out.mkdir(parents=True)
        self.tool = KiCad(log=str(self.out / "kicad.jsonl"))
        host.require(self.tool, "routing")
        self.python = str(host.python(self.tool.executable))
        layers = len(re.findall(r'^\t\t\(\d+ "[^"]+\.Cu" ', self.board.read_text(encoding="utf-8"), re.M))
        self.rules = {"planes": ["In1.Cu"] if layers == 4 else [], "layers": {}, "apart": [], **(json.loads(Path(rules).read_text()) if rules else {})}
        unknown = set(self.rules) - {"planes", "layers", "apart"}
        if unknown:
            raise ValueError(f"unknown rules: {sorted(unknown)}")
        self.rulefile = self.out / "rules.json"
        self.rulefile.write_text(json.dumps(self.rules, indent=1))
        self.start = self.folder("start")
        shutil.copy2(self.board, self.start)
        self.before = self.drc(self.start)
        self.attempts = []

    def folder(self, name):
        """A folder with the project, rules and schematic beside the board that will come into it."""
        d = self.out / name
        d.mkdir()
        for f in self.board.parent.iterdir():
            if f.is_file() and (f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_dru") or f.name in ("fp-lib-table", "sym-lib-table")):
                shutil.copy2(f, d / f.name)
        return d / self.board.name

    def worker(self, *args):
        r = subprocess.run([self.python, "-B", str(WORKER), *map(str, args)], capture_output=True, text=True, cwd=ROOT, timeout=600)
        if r.returncode:
            raise RuntimeError((r.stderr.strip() or r.stdout.strip()).splitlines()[-1])

    def drc(self, board):
        report = board.with_name("drc.json")
        subprocess.run([str(self.tool.executable), "pcb", "drc", "--schematic-parity", "--severity-all", "--refill-zones", "--save-board", "--format", "json",
                        "--output", str(report), str(board)], check=True, capture_output=True, timeout=600)
        return json.loads(report.read_text(encoding="utf-8"))

    def attempt(self, name, route):
        began, entry = time.monotonic(), {"router": name, "board": None}
        try:
            board = self.folder(name)
            route(board)
            entry["router_seconds"] = round(time.monotonic() - began, 1)
            report = self.drc(board)
            tracks = sum(len(re.findall(rf'\(segment\b(?:(?!\n\t\)).)*?\(layer "{re.escape(l)}"\)', board.read_text(encoding="utf-8"), re.S)) for l in self.rules["planes"])
            code = None
            if self.check:
                done = subprocess.run([a.replace("{board}", str(board)) for a in shlex.split(self.check, posix=os.name != "nt")], capture_output=True, text=True, cwd=ROOT, timeout=600)
                code = done.returncode
                board.with_name("check.txt").write_text(done.stdout + done.stderr, encoding="utf-8")
            entry.update(board=board.relative_to(self.out).as_posix(), open=len(report["unconnected_items"]), findings=sum((findings(report) - findings(self.before)).values()),
                         lacks=verdict(self.before, report, tracks, code))
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            entry["lacks"] = [f"did not finish: {exc}"]
        self.attempts.append(entry)
        print(f"{name}: {'passes' if not entry['lacks'] else '; '.join(entry['lacks'])}", flush=True)
        return not entry["lacks"]

    def own(self, start, board, what, stitch=True):
        """negotiate.cpp from `start`; what: ground (only vias to the ground layer) or all. Returns the ground vias made and asked for."""
        d, exe = board.parent, self.out / ("negotiate.exe" if os.name == "nt" else "negotiate")
        if not exe.exists():
            compiler = shutil.which("clang++") or shutil.which("g++")
            if not compiler:
                raise RuntimeError("our router needs a C++17 compiler")
            subprocess.run([compiler, "-O3", "-std=c++17", "-o", str(exe), str(WORKER.with_name("negotiate.cpp"))], check=True, capture_output=True, timeout=300)
        job, routed = d / f"{what}.job.txt", d / f"{what}.routed.json"
        self.worker("job", start, job, self.rulefile, what)
        done = subprocess.run([str(exe), str(job), str(routed)], capture_output=True, text=True, timeout=SECONDS)
        (d / f"{what}.log").write_text(done.stderr, encoding="utf-8")
        if done.returncode not in (0, 1):                                      # 1: conflicts are left; KiCad's check will show them
            raise RuntimeError(f"our router ended with {done.returncode}")
        result = json.loads(routed.read_text())
        if what == "ground" and not stitch:
            routed.write_text(json.dumps({**result, "stitch": []}))
        self.worker("put", start, routed, board, f"{job}.names.json")
        return sum(1 for path in result["paths"] if path["plane"]), len(re.findall(r"^conn ", job.read_text(), re.M))

    def freerouting(self, start, board):
        d, command = board.parent, freerouting()
        prepared, dsn, ses = d / "prepared.kicad_pcb", d / "design.dsn", d / "design.ses"
        for ext in (".kicad_pro", ".kicad_dru"):                               # without them KiCad exports one class for all nets
            if self.board.with_suffix(ext).is_file():
                shutil.copy2(self.board.with_suffix(ext), prepared.with_suffix(ext))
        self.worker("dsn", start, prepared, dsn, self.rulefile)
        dsn.write_text(with_rules(dsn.read_text(encoding="utf-8"), self.rules), encoding="utf-8")
        home = d / "home"
        home.mkdir()
        env = {**os.environ, "JAVA_TOOL_OPTIONS": f'-Duser.home="{home}" -Xmx{HEAP} -Dhttps.proxyHost=127.0.0.1 -Dhttps.proxyPort=9'}
        if sys.platform == "darwin":                                          # it sends usage data even when asked for its help
            command = ["/usr/bin/sandbox-exec", "-p", OFFLINE.format(d), *command]
        with open(d / "freerouting.log", "w", encoding="utf-8") as log:
            subprocess.run([*command, "--gui.enabled=false", "--usage_and_diagnostic_data.disable_analytics=true", "--router.automatic_neckdown=false",
                            "-de", str(dsn), "-do", str(ses), "-mp", "100", "-mt", "1"], check=True, stdout=log, stderr=subprocess.STDOUT, cwd=d, env=env, timeout=SECONDS)
        if not ses.is_file() or "0 of 0 SMD" in (d / "freerouting.log").read_text(encoding="utf-8"):
            raise RuntimeError("Freerouting wrote no result")
        if not self.rules["planes"]:
            return self.worker("ses", prepared, ses, board, start)
        routed = d / "freerouted.kicad_pcb"                                    # then the vias that tie the ground areas together (layout rule 7)
        for ext in (".kicad_pro", ".kicad_dru"):
            if self.board.with_suffix(ext).is_file():
                shutil.copy2(self.board.with_suffix(ext), routed.with_suffix(ext))
        self.worker("ses", prepared, ses, routed, start)
        self.own(routed, board, "ground")

    def run(self):
        start, ground = self.start, None
        if self.rules["planes"]:
            ground = self.folder("ground-vias")
            try:
                made, asked = self.own(self.start, ground, "ground", stitch=False)
                start, ground = ground, f"{made} of {asked} set before Freerouting"
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                ground = f"not set: {exc}"
            print("ground vias:", ground, flush=True)
        passed = False
        if freerouting():
            passed = self.attempt("freerouting", lambda b: self.freerouting(start, b))
        else:
            self.attempts.append({"router": "freerouting", "board": None, "lacks": ["not installed in build/tools; ask the user before installing it"]})
            print("freerouting: not installed", flush=True)
        if not passed:
            passed = self.attempt("own", lambda b: self.own(self.start, b, "all"))
        best = choose(self.attempts)
        if best:
            shutil.copytree((self.out / best["board"]).parent, self.out / "routed", ignore=lambda _, names: [n for n in names if not (n.startswith(self.board.stem + ".") or n.endswith("lib-table") or n in ("drc.json", "check.txt"))])
        report = {"passed": passed, "router": best and best["router"], "ground_vias": ground, "attempts": self.attempts, "rules": self.rules,
                  "already_on_the_start_board": sorted({f"{k}: {t}" for k, t, _ in findings(self.before)}), "manufacturing_ready": False}
        (self.out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m tools.routing.auto", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("board")
    parser.add_argument("out")
    parser.add_argument("--rules")
    parser.add_argument("--check")
    args = parser.parse_args(argv)
    try:
        report = Route(args.board, args.out, args.rules, args.check).run()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(f"{'Routed by' if report['passed'] else 'NOT PASSED. Best try:'} {report['router']}. See {Path(args.out) / 'report.json'}")
    for line in report["already_on_the_start_board"]:
        print("  on the start board already:", line)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
