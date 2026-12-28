"""What this computer has and lacks for the tools. `tools.report new` prints the list for the user at the start of every project.

    python3 -m tools.ready          (Windows: py -m tools.ready)

It needs no package and runs on any Python from 3.9, also on the wrong one: it looks for the right one and prints its path. It only looks. It installs
nothing, asks nobody on the network, and does not try whether an AI is signed in. It ends with 1 if something is missing that no project can do without.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

TESTED = (3, 14)
HOMES = ("~/.venvs/electronics-agent",)                                     # where README.md, "Set up" puts the Python for the tools
AIS = ("claude", "codex", "gemini")
PACKAGES = {"numpy": "the current calculation in the copper, the heat simulation and the radio noise estimate",
            "shapely": "the search for places that hang on one via (tools.pcb.single_vias), and tools.pcb.gerber_check",
            "gerbonara": "one of the two programs that compare the Gerber files with the board (tools.pcb.gerber_check); the other, tools/pcb/gerber_compare.py, does not need it",
            "PIL": "the drawings of tools.routing.gap_map and copper_map"}
NAMES = {"PIL": "Pillow"}
ASK = "import importlib.util as u,sys;print('.'.join(map(str,sys.version_info[:3])),*[n for n in sys.argv[1:] if u.find_spec(n)])"


def short(path):
    """A path without the user's name, so that it can stand in a report."""
    text, home = str(path), str(Path.home())
    return "~" + text[len(home):] if text.startswith(home + os.sep) else text


def pythons():
    """The Pythons to look at: the one that runs this, the active environment, and the folder that the README names."""
    inside = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    folders = [os.environ.get("VIRTUAL_ENV"), *HOMES]
    return list(dict.fromkeys([sys.executable, *[str(p) for p in (Path(f).expanduser() / inside for f in folders if f) if p.is_file()]]))


def look(python):
    """(version, packages it has) of a Python; None if it does not run."""
    try:
        done = subprocess.run([python, "-c", ASK, *PACKAGES], capture_output=True, text=True, timeout=30)
        version, *found = done.stdout.split()
        return tuple(int(n) for n in version.split(".")), set(found)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def best(seen):
    """The Python for the tools: numpy counts most, then the tested version, then the other packages. The first one wins a draw."""
    return max(seen, key=lambda p: ("numpy" in seen[p][1], seen[p][0][:2] >= TESTED, len(seen[p][1]))) if seen else None


def compiler():
    if sys.platform == "darwin":                                             # without the tools of Apple, clang++ exists and only opens a window that offers them
        try:
            if subprocess.run(["xcode-select", "-p"], capture_output=True, timeout=20).returncode:
                return None
        except (OSError, subprocess.SubprocessError):
            return None
    return shutil.which("clang++") or shutil.which("g++")


def kicad():
    """(version, path) of KiCad; ValueError says what is wrong."""
    from tools.kicad_cli import KiCad, host
    with TemporaryDirectory(prefix="electronics-ready-") as scratch:
        try:
            tool = KiCad(log=Path(scratch) / "kicad.jsonl", timeout=60)
            host.require(tool, "This project")
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            raise ValueError(str(exc)) from exc
    return tool.version, tool.executable


def reviewers():
    """The AI programs that a command line can start. An AI in another app or in a browser is not seen."""
    from tools.coordinator import executable
    found = []
    for name in AIS:
        try:
            if shutil.which("gemini") if name == "gemini" else executable(name):
                found.append(name)
        except (OSError, ValueError):
            pass
    return found


def findings():
    """[(state, thing, what was found or what does not work without it, how to get it)]; state is "ok", "missing" (no project without it) or "without" (parts of the work)."""
    out = []
    try:
        version, path = kicad()
        out.append(("ok", "KiCad", f"{version}, with its own ngspice for the simulation", ""))
    except ValueError as exc:
        out.append(("missing", "KiCad", f"{exc}. Without it: no schematic, board, check or simulation", "README.md, \"What you need\", names the versions"))
    seen = {p: got for p, got in ((p, look(p)) for p in pythons()) if got}
    use = best(seen)
    version, has = seen.get(use, ((0,), set()))
    if use:
        old = "" if version[:2] >= TESTED else f"; tested is {'.'.join(map(str, TESTED))}, so some tools may fail"
        out.append(("ok" if not old else "without", "Python", f"{'.'.join(map(str, version))}{old}", "" if not old else "README.md, \"Set up\""))
    for package, needed in PACKAGES.items():
        name = NAMES.get(package, package)
        out.append(("ok", name, "found", "") if package in has else ("without", name, f"without it these do not work: {needed}", "README.md, \"Set up\"" if package == "numpy" else f"a Python package: {short(use or 'python')} -m pip install {name}"))
    cc = compiler()
    out.append(("ok", "C++ compiler", Path(cc).name, "") if cc else ("without", "C++ compiler", "without it these do not work: our own router and the heat simulation", "Mac: xcode-select --install. Otherwise clang++ or g++"))
    from tools.routing import auto
    out.append(("ok", "Freerouting", "2.5.0", "") if auto.freerouting() else
               ("without", "Freerouting", "without it our own router does the work alone; it is meant to come second", f"README.md, \"Set up\"; it belongs in {short(auto.HOME)}. If this computer has it in another copy of the agent, a link to that build/tools is enough"))
    ais = reviewers()
    out.append(("ok", "Second AI", " and ".join(ais), "") if len(ais) > 1 else
               ("without", "Second AI", f"only {ais[0]} was found" if ais else "no AI program was found on the command line", "ask the user who shall review (AGENTS.md, \"Engineering Decision Ownership\"). An AI in another app or in a browser is not seen here"))
    return out, use


def lacking(found, use):
    """What is not on this computer, as the user is told it at the start of a project."""
    gaps = [f for f in found if f[0] != "ok"]
    out = ["Not on this computer:"] if gaps else ["This computer has everything that the tools need."]
    for state, thing, words, get in gaps:
        out += [f" - {thing}{' (no project without it)' if state == 'missing' else ''}: {words}", f"   To get it: {get}"]
    return "\n".join([*out, *(["Nothing is installed without your yes."] if gaps else []), *([f"Python for the tools: {short(use)}"] if use else [])])


def main():
    found, use = findings()
    marks = {"ok": "ok      ", "missing": "MISSING ", "without": "lacks   "}
    for state, thing, words, get in found:
        print(f"{marks[state]}{thing}: {words}" + (f"\n        To get it: {get}" if get else ""))
    if use:
        print(f"\nUse this Python for everything in tools/: {short(use)}" + ("" if Path(use) == Path(sys.executable) else "\nIt is not the one that runs this check."))
    if any(state != "ok" for state, *_ in found):
        print("\nTell the user in your first message what is missing, what does not work without it, and how to get it. Install nothing without their yes.")
    return int(any(state == "missing" for state, *_ in found) or not use)


if __name__ == "__main__":
    sys.exit(main())
