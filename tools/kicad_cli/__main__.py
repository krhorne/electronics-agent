import argparse
import json
import sys

from .runner import KiCad, OperationError


def main():
    parser = argparse.ArgumentParser(description="KiCad 10 verification and export tools")
    parser.add_argument("--kicad-cli", help="Explicit path; otherwise KICAD_CLI/PATH/Program Files")
    parser.add_argument("--log", default="logs/kicad.jsonl")
    parser.add_argument("--timeout", type=float, default=120)
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("detect")
    for name in ("erc", "drc", "bom", "netlist", "gerbers", "drill"):
        operation = sub.add_parser(name)
        operation.add_argument("source")
        operation.add_argument("--output", required=True)
        if name == "gerbers":
            operation.add_argument("--layers", required=True)
    args = parser.parse_args()
    try:
        tool = KiCad(args.kicad_cli, args.log, args.timeout)
        result = tool.inspect() if args.operation == "detect" else tool.execute(
            args.operation, args.source, args.output, layers=getattr(args, "layers", None))
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, KeyError, OperationError) as exc:
        print(str(exc), file=sys.stderr)
        return getattr(exc, "exit_code", 1)
    except Exception as exc:
        print(f"Operation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
