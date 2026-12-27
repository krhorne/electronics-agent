import argparse
import json
from .engine import generate, verify

parser=argparse.ArgumentParser(description='Topology-independent native schematic synthesis (no PCB operations)')
sub=parser.add_subparsers(dest='action',required=True)
g=sub.add_parser('generate');g.add_argument('spec');g.add_argument('--output',required=True)
v=sub.add_parser('verify');v.add_argument('spec');v.add_argument('schematic');v.add_argument('--output-dir',required=True)
args=parser.parse_args()
result=generate(args.spec,args.output) if args.action=='generate' else verify(args.spec,args.schematic,args.output_dir)
print(json.dumps(result,indent=2))
