import argparse
import json
import sys
from .pipeline import route_board


def main():
    parser=argparse.ArgumentParser(description="Phase 2C orthogonal F.Cu routing with native validation")
    parser.add_argument("source")
    parser.add_argument("--output-dir",required=True)
    parser.add_argument("--config",required=True)
    parser.add_argument("--log",default="logs/phase2c.jsonl")
    args=parser.parse_args()
    try:
        result=route_board(args.source,args.output_dir,args.config,args.log)
        print(json.dumps(result,indent=2))
        return 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        return getattr(exc,"exit_code",1)


if __name__=="__main__":
    sys.exit(main())
