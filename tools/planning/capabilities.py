"""Schematic-stage capability assessment; never authorizes physical generation.

The existing Phase 3A assessment continues qualifying its complete physical LED
pipeline. This separate assessment admits generalized v2 schematics only.
"""
import argparse
import json
from tools.schematic.generator import load_spec
from tools.synthesis.engine import resolve
from tools.kicad_cli import KiCad

def assess_schematic(path):
    try:
        model=resolve(load_spec(path),KiCad(log='logs/phase3b.jsonl'))
        return {'schematic_model_supported':True,'native_erc_required':True,'manual_gui_required':True,
                'layout_feasibility':'must be proved by generic wire router; no topology whitelist',
                'components_retained':len(model['entries']),**model['downstream']}
    except (ValueError,OSError,KeyError,TypeError) as exc:
        return {'schematic_model_supported':False,'blockers':[str(exc)],'pcb_generation_supported':False,
                'routing_supported':False,'approval_required':True}

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('spec');args=parser.parse_args()
    print(json.dumps(assess_schematic(args.spec),indent=2))
