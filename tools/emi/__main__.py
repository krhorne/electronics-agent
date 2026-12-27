"""python -m tools.emi check [--output checks.json]     the field solver against textbooks and a second method, under a minute; needs numpy"""
import argparse
import json
from pathlib import Path

from . import wires


def main():
    a = argparse.ArgumentParser(prog="python -m tools.emi", description=__doc__)
    a.add_argument("command", choices=["check"])
    a.add_argument("--output")
    a = a.parse_args()
    found = wires.checks()
    for c in found:
        print(("right" if c["right"] else "WRONG"), c["what"], c["got"], "expected", round(c["expected"], 3), "+-", c["tolerance"])
    if a.output:
        Path(a.output).write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
    raise SystemExit(sum(not c["right"] for c in found))


if __name__ == "__main__":
    main()
