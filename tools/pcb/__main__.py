import argparse
import json
import sys
from .generator import generate


def main():
    parser=argparse.ArgumentParser(description="KiCad Phase 2B Stage 1 (unrouted)")
    parser.add_argument("--log",default="logs/phase2b.jsonl")
    parser.add_argument("spec")
    parser.add_argument("--output-dir",required=True)
    args=parser.parse_args()
    try:
        print(json.dumps(generate(args.spec,args.output_dir,args.log),indent=2))
        return 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        return getattr(exc,"exit_code",1)


if __name__=="__main__":
    sys.exit(main())
