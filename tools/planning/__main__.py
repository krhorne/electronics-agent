import argparse
import json
import sys
from .workflow import review,approve,generate


def main():
    parser=argparse.ArgumentParser(description="Validate Codex-authored engineering plans; never parse arbitrary natural language")
    commands=parser.add_subparsers(dest="action",required=True)
    r=commands.add_parser("review");r.add_argument("plan");r.add_argument("--output-dir",required=True)
    a=commands.add_parser("approve");a.add_argument("plan");a.add_argument("--review",required=True);a.add_argument("--output",required=True);a.add_argument("--statement",required=True);a.add_argument("--acknowledge-assumptions",action="store_true")
    g=commands.add_parser("generate");g.add_argument("plan");g.add_argument("--approval",required=True);g.add_argument("--output-dir",required=True)
    args=parser.parse_args()
    try:
        if args.action=="review":result=review(args.plan,args.output_dir)
        elif args.action=="approve":result=approve(args.plan,args.review,args.output,args.statement,args.acknowledge_assumptions)
        else:result=generate(args.plan,args.approval,args.output_dir)
        print(json.dumps(result,indent=2))
        return 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        return getattr(exc,"exit_code",1)


if __name__=="__main__":
    sys.exit(main())
