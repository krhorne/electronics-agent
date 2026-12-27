"""Unrouted placement-trial adapter for verified hierarchical v2 schematics.

No routing, board-insulation qualification or manufacturing release capability.
"""
from collections import Counter
import json,re,shutil,sys
from pathlib import Path
import xml.etree.ElementTree as ET
from tools.kicad_cli import KiCad,host
from tools.kicad_cli.runner import command,fingerprint
from tools.schematic.library import Library
from tools.schematic.sexpr import n,dumps,parse,children,child
from tools.synthesis.hierarchy import partition,compare
from .verify import verify_board


def prepare(circuit,netlist,manifest,model,footprint_root):
    compare(circuit,model,netlist,manifest)
    root=ET.parse(netlist).getroot();nodes={}
    for net in root.findall('nets/net'):
        for node in net.findall('node'):
            key=(node.get('ref'),node.get('pin'))
            if key in nodes:raise ValueError('Duplicate netlist endpoint')
            nodes[key]={'net':net.get('name'),'type':node.get('pintype'),'name':node.get('pinfunction','')}
    physical={c['reference']:c for c in circuit['components'] if not c['reference'].startswith('#')}
    plan={'name':'design','footprint_root':str(footprint_root),'components':[],
        'board':{'origin_mm':[10,10],'size_mm':[280,220],'thickness_mm':1.6,
                 'edge_clearance_mm':5.,'footprint_gap_mm':3.}}
    for exported in root.findall('components/comp'):
        ref=exported.get('ref');c=physical[ref];pins=c['pins']
        if any((ref,pin) not in nodes for pin in pins):raise ValueError('Missing pin in exported netlist')
        # XML includes unique single-pad nets for explicit no-connects; retain
        # both those names and pintype +no_connect for native parity semantics.
        for pin,mapping in pins.items():
            # Explicit NC flag on a pin exports as '<type>+no_connect'; a pin whose own electrical type is
            # no-connect (manufacturer NC) exports as plain 'no_connect'. Both are no-connect semantics.
            exported_nc='no_connect' in nodes[(ref,pin)]['type'].split('+')
            if isinstance(mapping,dict)!=exported_nc:raise ValueError('No-connect semantics mismatch')
        props={p.get('name'):p.get('value','') for p in exported.findall('property')}
        sheet=exported.find('sheetpath');stamp=exported.findtext('tstamps').split()
        if len(stamp)!=1:raise ValueError('Ambiguous schematic identity')
        plan['components'].append({'reference':ref,'value':c['value'],'footprint':c['footprint']['library_id'],
            'path':sheet.get('tstamps').rstrip('/')+'/'+stamp[0],
            'sheetfile':props['Sheetfile'],'sheetname':sheet.get('names'),
            'filters':props.get('ki_fp_filters',''),'placement':[0,0,0],
            'pad_nets':{pin:nodes[(ref,pin)]['net'] for pin in pins},
            'pin_types':{pin:nodes[(ref,pin)]['type'] for pin in pins},
            'pin_names':{pin:nodes[(ref,pin)]['name'] for pin in pins}})
    if {c['reference'] for c in plan['components']}!=set(physical):raise ValueError('Missing physical component')
    return plan


def unchanged(source,manifest):
    """The schematic files in this folder are the ones that were verified. They are looked up here by name: the path in the record is where they were that day."""
    for row in [manifest['root'],*[v['source'] for v in manifest['sheets']]]:
        file=source/'native'/re.split(r'[\\/]',row['path'])[-1]
        if not file.is_file() or fingerprint(file)['sha256']!=row['sha256']:raise ValueError(f'Schematic changed after verification: {file.name}')


def generate(source_revision,output,log='logs/pcb-trial.jsonl'):
    source=Path(source_revision).resolve();output=Path(output).resolve()
    if output.exists():raise ValueError('New trial revision directory required')
    gui=json.loads((source/'validation/gui-confirmation.json').read_text())
    if gui['gui_compatibility']!='confirmed by user':raise ValueError('Source schematic needs GUI confirmation')
    manifest=json.loads((source/'native/generation.json').read_text())
    unchanged(source,manifest)
    tool=KiCad(log=log)
    host.require(tool,'The trial board')
    circuit=json.loads((source/'source/circuit.json').read_text());sheets=json.loads((source/'source/sheets.json').read_text())
    base=host.share(tool.executable)
    model,_=partition(circuit,sheets,Library(source/'source/libraries',[base/'symbols']),base/'footprints')
    plan=prepare(circuit,source/'validation/netlist.xml',manifest,model,base/'footprints')
    output.mkdir(parents=True);native=output/'native';native.mkdir();validation=output/'validation';validation.mkdir()
    (output/'source').mkdir();shutil.copytree(source/'source/libraries',output/'source/libraries')
    for path in (source/'native').iterdir():
        if path.suffix in ('.kicad_sch','.kicad_pro') or path.name=='sym-lib-table':shutil.copy2(path,native/path.name)
    # Re-export from the exact staged native hierarchy before board construction.
    tool.netlist(native/'design.kicad_sch',validation/'netlist.xml')
    compare(circuit,model,validation/'netlist.xml',manifest)
    (output/'plan-input.json').write_text(json.dumps(plan,indent=2),encoding='utf-8')
    (output/'source/circuit.json').write_text(json.dumps(circuit,indent=2),encoding='utf-8')
    (output/'source/sheets.json').write_text(json.dumps(sheets,indent=2),encoding='utf-8')
    table=n('fp_lib_table',n('version',7))
    for family in sorted({c['footprint'].split(':')[0] for c in plan['components']}):
        table.append(n('lib',n('name',family),n('type','KiCad'),n('uri',str(base/'footprints'/(family+'.pretty')).replace('\\','/')),n('options',''),n('descr','Installed library; trial only')))
    (native/'fp-lib-table').write_text(dumps(table)+'\n',encoding='utf-8')
    board=native/'design.kicad_pcb'
    worker=command([host.python(tool.executable),Path(__file__).with_name('hierarchy_worker.py'),
        output/'plan-input.json',board,output/'plan.json',validation/'native.json'],log,timeout=120)
    if worker.returncode:raise RuntimeError('Native trial worker failed: '+worker.stderr)
    final_plan=json.loads((output/'plan.json').read_text())
    independent=verify_board(board,validation/'netlist.xml',final_plan,source/'validation/netlist.xml')
    (validation/'independent.json').write_text(json.dumps(independent,indent=2),encoding='utf-8')
    drc=command([tool.executable,'pcb','drc','--schematic-parity','--severity-all','--exit-code-violations','--format','json',
        '--output',validation/'drc.json',board],log,timeout=120)
    if drc.returncode not in (0,5):raise RuntimeError('DRC execution failed: '+drc.stderr)
    report=json.loads((validation/'drc.json').read_text(encoding='utf-8-sig'))
    classification={'exit_code':drc.returncode,'passed':drc.returncode==0,
        'ordinary_violations':report['violations'],'schematic_parity':report['schematic_parity'],
        'expected_unconnected_findings':len(report['unconnected_items']),
        'unconnected_types':dict(Counter(v['type'] for v in report['unconnected_items'])),
        'ignored_checks':report.get('ignored_checks',[]),'included_severities':report.get('included_severities',[])}
    (validation/'drc-classification.json').write_text(json.dumps(classification,indent=2),encoding='utf-8')
    unchanged(source,manifest)
    summary={'trial':'unrouted placement and package review only','native_board':fingerprint(board),
        'components':independent['component_count'],'pads':independent['pad_count'],
        'native_save_reload_and_path_lookup':True,'independent_endpoints_and_uuid_paths_match':True,
        'source_revision_unchanged':True,'board_mm':plan['board']['size_mm'],'copper_layers':2,
        'tracks_vias_zones':0,'drc':classification,'gui':'pending manual inspection',
        'manufacturing_ready':False,'isolation_qualified':False,'routing_supported':False,
        'source_hashes':[fingerprint(path) for path in (source/'native').glob('*.kicad_sch')],
        'footprint_sources':model['footprints']}
    (validation/'report.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    return summary


if __name__=='__main__':
    summary=generate(sys.argv[1],sys.argv[2])
    print(json.dumps({k:v for k,v in summary.items() if k not in ('drc','source_hashes','footprint_sources')},indent=2))
    print('DRC:',summary['drc']['exit_code'],'ordinary:',len(summary['drc']['ordinary_violations']),
        'parity:',len(summary['drc']['schematic_parity']),'unconnected:',summary['drc']['expected_unconnected_findings'])
