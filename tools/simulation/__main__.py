"""Command line: simulate a schema-v2 circuit with a simulation specification.

    python -m tools.simulation run CIRCUIT.json SIMULATION.json --output build/sim-run1
    python -m tools.simulation run CIRCUIT.json SIMULATION.json --output DIR --source sources/03.lib=path

The circuit is first validated against the installed KiCad libraries, exactly as
for schematic generation. The output directory must be new.
"""
import argparse
import json
from pathlib import Path
import sys

from .runner import run, worker


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    simulate = commands.add_parser("run", help="Validate the circuit, simulate every corner and judge measurements")
    simulate.add_argument("circuit")
    simulate.add_argument("simulation")
    simulate.add_argument("--output", required=True, help="New directory for netlists, vectors and results")
    simulate.add_argument("--source", action="append", default=[],
                          help="NAME=PATH vendor model file referenced by a model's source_file")
    simulate.add_argument("--sheets", help="sheets.json for a hierarchical circuit")
    simulate.add_argument("--symbol-lib", action="append", default=[],
                          help="Additional project symbol library directory (searched before installed)")
    simulate.add_argument("--footprint-lib", action="append", default=[],
                          help="Additional project footprint root (a directory of .pretty libraries), searched "
                               "before the installed footprints")
    work = commands.add_parser("worker", help=argparse.SUPPRESS)
    work.add_argument("request")
    work.add_argument("result")
    args = parser.parse_args(argv)
    if args.command == "worker":
        worker(args.request, args.result)
        return 0
    from tools.coordinator import resolve_circuit, read_json
    circuit = read_json(Path(args.circuit))
    spec = read_json(Path(args.simulation))
    sheets = None
    if args.sheets:
        sheets = json.loads(Path(args.sheets).read_text(encoding="utf-8-sig"))
        sheets = sheets["sheets"] if isinstance(sheets, dict) else sheets
    resolve_circuit(circuit, sheets, extra_symbol_roots=[Path(p) for p in args.symbol_lib],
                    extra_footprint_roots=[Path(p) for p in args.footprint_lib])
    sources = {}
    for item in args.source:
        name, _, path = item.partition("=")
        sources[name] = Path(path).read_text(encoding="utf-8-sig")
    output = Path(args.output)
    if output.exists():
        parser.error("--output must be a new directory")
    summary = run(circuit, spec, output, sources=sources)
    print(json.dumps({k: summary[k] for k in ("passed", "failed_corners", "failed_measures", "warnings")}, indent=2))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
