import argparse
import json
from pathlib import Path
import sys
from datetime import datetime, timezone

from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import audit, fingerprint
from .generator import assert_connectivity, generate, load_spec
from .library import Library


def main():
    parser = argparse.ArgumentParser(description="Phase 2A native KiCad schematic generator")
    parser.add_argument("--log", default="logs/phase2a.jsonl")
    parser.add_argument("--kicad-cli")
    parser.add_argument("--library-root")
    sub = parser.add_subparsers(dest="action", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("spec")
    gen.add_argument("--output", required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("spec")
    verify.add_argument("schematic")
    verify.add_argument("--output-dir", required=True)
    confirm = sub.add_parser("confirm-gui", help="Record an explicit user's manual GUI-open report")
    confirm.add_argument("schematic")
    confirm.add_argument("--statement", required=True)
    confirm.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        if args.action == "generate":
            result = generate(args.spec, args.output, library_root=args.library_root,
                              log=args.log, executable=args.kicad_cli)
        elif args.action == "confirm-gui":
            if not args.statement.strip():
                raise ValueError("A user's explicit manual-open statement is required")
            schematic = Path(args.schematic).resolve()
            if schematic.suffix != ".kicad_sch" or not schematic.is_file():
                raise ValueError("Confirmation requires an existing .kicad_sch file")
            result = {"type": "manual_confirmation", "source": "user_reported_manual_open",
                      "recorded_time_utc": datetime.now(timezone.utc).isoformat(),
                      "schematic": fingerprint(schematic), "statement": args.statement,
                      "gui_compatibility": "confirmed_by_user",
                      "scope": "Manual GUI open and reported symbol/label appearance for this file hash"}
            with Path(args.output).open("x", encoding="utf-8") as stream:
                json.dump(result, stream, indent=2)
                stream.write("\n")
            audit(args.log, result)
        else:
            directory = Path(args.output_dir)
            if directory.exists():
                raise ValueError("Verification directory must be new")
            tool = KiCad(args.kicad_cli, log=args.log)
            host.require(tool, "Phase 2A verification")
            directory.mkdir(parents=True)
            # Both operations run even when ERC has genuine findings.
            erc_error = None
            try:
                erc_result = tool.erc(args.schematic, directory / "erc.json")
            except Exception as exc:
                erc_error = exc
            netlist_result = tool.netlist(args.schematic, directory / "netlist.xml")
            library = Library(args.library_root or host.share(tool.executable) / "symbols")
            result = assert_connectivity(load_spec(args.spec), directory / "netlist.xml", log=args.log, library=library)
            if erc_error:
                raise erc_error
            result = {"passed": True, "schematic": fingerprint(Path(args.schematic)),
                      "specification": fingerprint(Path(args.spec)), "erc": erc_result,
                      "netlist": netlist_result, "connectivity": result,
                      "gui_compatibility": "pending_manual_open_confirmation",
                      "gui_confirmation": None}
            report = directory / "verification.json"
            with report.open("x", encoding="utf-8") as stream:
                json.dump(result, stream, indent=2)
                stream.write("\n")
            audit(args.log, {"type": "validation", "operation": "schematic_verify",
                             "passed": True, "artifact": fingerprint(report),
                             "gui_compatibility": result["gui_compatibility"]})
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return getattr(exc, "exit_code", 1)


if __name__ == "__main__":
    sys.exit(main())
