"""Native multi-sheet composition with whole-circuit electrical validation.

Only declared cross-sheet nets use global signal labels. Local signal wires
continue to use the existing geometry-aware renderer. No numeric rule waivers.
"""
from collections import Counter,defaultdict
from copy import deepcopy
import json,re
from pathlib import Path
from uuid import uuid4,UUID
import xml.etree.ElementTree as ET
from tools.schematic.library import Library
from tools.schematic.sexpr import n,Atom,parse,dumps,child,children
from tools.schematic.generator import SCHEMATIC_VERSION
from tools.kicad_cli import KiCad
from tools.kicad_cli.runner import fingerprint
from .model import validate
from .engine import render


def partition(circuit,sheets,library,footprints,capacity=256,derived_power=False,max_sheets=32):
    # max_sheets is opt-in: more than 32 sheets also need a larger root sheet (generate's root_paper and columns).
    if type(max_sheets) is not int or not 32<=max_sheets<=64:raise ValueError('max_sheets is an opt-in limit of 32 to 64')
    if not isinstance(sheets,list) or not 1<=len(sheets)<=max_sheets:raise ValueError(f'Need 1..{max_sheets} sheets')
    refs=[c['reference'] for c in circuit['components']]
    allocated=[];names=set()
    for sheet in sheets:
        if set(sheet)!={'name','references','notes'} or not re.fullmatch('[A-Za-z][A-Za-z0-9_-]{0,47}',sheet['name']):
            raise ValueError('Invalid sheet declaration')
        if sheet['name'] in names or not 1<=len(sheet['references'])<=40:raise ValueError('Duplicate sheet or sheet exceeds 40 instances')
        names.add(sheet['name']);allocated+=sheet['references']
    if Counter(allocated)!=Counter(refs) or len(set(allocated))!=len(allocated):raise ValueError('Every component must appear on exactly one sheet')
    model=validate(circuit,library,footprints,hierarchical=True,capacity=capacity,derived_power=derived_power)
    ownership={ref:s['name'] for s in sheets for ref in s['references']}
    cross={net for net,members in model['endpoints'].items() if len({ownership[r] for r,_,_ in members})>1}
    result=[]
    for sheet in sheets:
        entries=[deepcopy(e) for e in model['entries'] if e['component']['reference'] in sheet['references']]
        endpoints={net:[v for v in members if v[0] in sheet['references']] for net,members in model['endpoints'].items()}
        endpoints={net:members for net,members in endpoints.items() if members}
        sub={'entries':entries,'nets':{net:model['nets'][net] for net in endpoints},'endpoints':endpoints,
             'external_nets':cross&set(endpoints),'hierarchical_layout':True}
        result.append((sheet,sub))
    return model,result


TITLE='ENGINEERING DRAFT'
BANNER='Schematic draft. NO MANUFACTURING RELEASE.'


def generate(circuit,sheets,out,library_root,footprint_root,project='design',fallback_roots=(),
             title=TITLE,banner=BANNER,capacity=256,derived_power=False,revision='Schematic r1',
             max_sheets=32,root_paper='A2'):
    # root_paper: the sheet symbols stand in rows of 4 (A2), 6 (A1) or 8 (A0); they must all lie on the page.
    columns,page_height={'A2':(4,420.0),'A1':(6,594.0),'A0':(8,841.0)}[root_paper]
    if len(sheets)>32 and 38.1+(len(sheets)-1)//columns*45.72+33.02>page_height-60:raise ValueError('Root sheet too small: choose a larger root_paper')
    out=Path(out)
    if out.exists():raise ValueError('New output directory required')
    model,parts=partition(circuit,sheets,Library(library_root,fallback_roots),footprint_root,capacity,derived_power,max_sheets)
    out.mkdir(parents=True);root_id=str(uuid4())
    root=n('kicad_sch',n('version',SCHEMATIC_VERSION),n('generator','electronics_agent'),n('uuid',root_id),n('paper',root_paper),
        n('title_block',n('title',title),n('rev',revision)),n('lib_symbols'))
    mapping={};manifest=[]
    for index,(sheet,sub) in enumerate(parts,2):
        sid=str(uuid4());name=sheet['name'];path=f'/{root_id}/{sid}'
        native,layout=render({'name':name},sub,project);tree=parse(native)
        child(child(tree,'title_block'),'rev')[1]='Schematic draft'
        for symbol in children(tree,'symbol'):
            ref=next(p[2] for p in children(symbol,'property') if p[1]=='Reference')
            child(child(child(symbol,'instances'),'project'),'path')[1]=path
            mapping[ref]={'uuid':child(symbol,'uuid')[1],'sheetpath':f'/{sid}/','instance_path':path}
        tree[:]=[v for v in tree if not(isinstance(v,list) and v and v[0]=='sheet_instances')]
        for note_index,note in enumerate(sheet['notes']):
            tree.append(n('text',note,n('at',25.4,267.97+note_index*3.81,0),n('effects',n('font',n('size',1.27,1.27)),n('justify',Atom('left'))),n('uuid',str(uuid4()))))
        target=out/(name+'.kicad_sch');target.write_text(dumps(tree)+'\n',encoding='utf-8')
        x=25.4+(index-2)%columns*139.7;y=38.1+(index-2)//columns*45.72
        root.append(n('sheet',n('at',x,y),n('size',101.6,30.48),n('stroke',n('width',.1524),n('type',Atom('default'))),
            n('fill',n('color',0,0,0,0)),n('uuid',sid),
            n('property','Sheetname',name,n('at',x,y-2.54,0),n('effects',n('font',n('size',1.27,1.27)),n('justify',Atom('left')))),
            n('property','Sheetfile',target.name,n('at',x,y+33.02,0),n('effects',n('font',n('size',1.27,1.27)),n('justify',Atom('left')))),
            n('instances',n('project',project,n('path','/'+root_id,n('page',str(index)))))))
        manifest.append({'sheet':name,'instances':len(sub['entries']),'wire_segments':len(layout['wires']),
            'cross_sheet_nets':sorted(sub['external_nets']),'source':fingerprint(target)})
    root.append(n('sheet_instances',n('path','/',n('page','1'))));root.append(n('embedded_fonts',Atom('no')))
    root.append(n('text',banner,
        n('at',25.4,25.4,0),n('effects',n('font',n('size',1.52,1.52)),n('justify',Atom('left'))),n('uuid',str(uuid4()))))
    target=out/(project+'.kicad_sch');target.write_text(dumps(root)+'\n',encoding='utf-8')
    report={'root':fingerprint(target),'sheets':manifest,'instances':mapping,'gui':'pending manual inspection'}
    if derived_power:report['derived_rails']=model['derived_rails']
    (out/'generation.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return model,report


def compare(circuit,model,xml,manifest):
    """Compare every physical pin endpoint from independently exported XML."""
    root=ET.parse(xml).getroot()
    uuids=[]
    def collect(node):
        if node and node[0]=='uuid':UUID(node[1]);uuids.append(node[1])
        for item in node:
            if isinstance(item,list):collect(item)
    directory=Path(manifest['root']['path']).parent
    for file in directory.glob('*.kicad_sch'):collect(parse(file.read_text(encoding='utf-8-sig')))
    if len(uuids)!=len(set(uuids)):raise ValueError('Duplicate hierarchical native UUID')
    expected={e['component']['reference']:e for e in model['entries'] if not e['virtual']}
    actual={c.get('ref'):c for c in root.findall('components/comp')}
    if set(expected)!=set(actual):raise ValueError('Exported component set mismatch')
    nets=defaultdict(set);nc=set()
    for ref,e in expected.items():
        c=e['component'];a=actual[ref];lib=a.find('libsource');identity=manifest['instances'][ref]
        if a.findtext('value')!=c['value'] or a.findtext('footprint')!=c['footprint']['library_id']:
            raise ValueError('Exported value/footprint mismatch: '+ref)
        if lib is None or lib.get('lib')+':'+lib.get('part')!=c['symbol']:raise ValueError('Exported library mismatch')
        parts=[p for p in root.findall('libparts/libpart') if p.get('lib')+':'+p.get('part')==c['symbol']]
        if len(parts)!=1:raise ValueError('Missing or duplicate exported library')
        pin_table={p.get('num'):(p.get('name',''),p.get('type')) for p in parts[0].findall('pins/pin')}
        if pin_table!={number:(pin['name'],pin['electrical_type']) for number,pin in e['symbol']['pins'].items()}:
            raise ValueError('Exported pin names/types mismatch: '+ref)
        if a.findtext('tstamps')!=identity['uuid'] or a.find('sheetpath').get('tstamps')!=identity['sheetpath']:
            raise ValueError('Exported hierarchical identity mismatch: '+ref)
        for pin,mapping in c['pins'].items():
            if isinstance(mapping,dict):nc.add((ref,pin))
            else:nets[mapping].add((ref,pin))
    observed={};seen=set();actual_nc=set()
    for net in root.findall('nets/net'):
        endpoints={(node.get('ref'),node.get('pin')) for node in net.findall('node')}
        if seen&endpoints:raise ValueError('Duplicate exported endpoint')
        seen|=endpoints
        if endpoints&nc:
            if len(endpoints)!=1 or not endpoints<=nc:raise ValueError('Connected explicit NC')
            actual_nc|=endpoints;continue
        name=net.get('name').lstrip('/')
        # Sheet-local net names carry the sheet name in XML.
        name=name.rsplit('/',1)[-1]
        if name in observed:raise ValueError('Unexpected split or duplicate net '+name)
        observed[name]=endpoints
    if dict(nets)!=observed or nc!=actual_nc:raise ValueError('Independent net endpoint mismatch')
    return {'passed':True,'physical_components':len(expected),'physical_pins':len(seen),
        'nets':{net:sorted(members) for net,members in observed.items()},'explicit_nc':sorted(nc),
        'hierarchical_paths_verified':True}
