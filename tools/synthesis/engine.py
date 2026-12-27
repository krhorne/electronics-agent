"""Native KiCad rendering and independent XML endpoint/identity verification."""
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4, UUID
import xml.etree.ElementTree as ET
from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import audit, fingerprint
from tools.schematic.generator import load_spec, SCHEMATIC_VERSION
from tools.schematic.library import Library
from tools.schematic.sexpr import n, Atom, children, child, dumps, parse
from .model import validate
from .layout import route
from .native_graph import verify_virtual

LOG='logs/phase3b.jsonl'
def uid(): return n('uuid',str(uuid4()))
def text_effects(hidden=False):
    effects=n('effects',n('font',n('size',1.27,1.27)))
    if hidden:effects.append(n('hide',Atom('yes')))
    return effects

def resolve(spec,tool):
    return validate(spec,Library(host.share(tool.executable)/'symbols'),host.share(tool.executable)/'footprints')

def render(spec,model,project_name):
    layout=route(model); root_id=str(uuid4())
    root=n('kicad_sch',n('version',SCHEMATIC_VERSION),n('generator','electronics_agent'),n('generator_version','3B'),
           n('uuid',root_id),n('paper','A3'),n('title_block',n('title',spec['name']),n('rev','Phase 3B')))
    definitions={e['symbol']['library_id']:deepcopy(e['symbol']['definition']) for e in model['entries']}
    # Explicitly expose hidden pins. Never rely on implicit hidden-name connections.
    for definition in definitions.values():
        for unit in children(definition,'symbol'):
            for pin in children(unit,'pin'):
                pin[:]=[v for v in pin if v != 'hide' and v != ['hide','yes']]
    root.append(n('lib_symbols',*[definitions[k] for k in sorted(definitions)]))
    for e in model['entries']:
        c=e['component'];x,y=e['at'];virtual=e['virtual']
        s=n('symbol',n('lib_id',c['symbol']),n('at',x,y,c.get('rotation',0)),n('unit',1),n('body_style',1),
            n('exclude_from_sim',Atom('no')),n('in_bom',Atom('no' if virtual else 'yes')),
            n('on_board',Atom('no' if virtual else 'yes')),n('in_pos_files',Atom('no' if virtual else 'yes')),n('dnp',Atom('no')),uid())
        properties=[('Reference',c['reference'],*e['fields'][0],virtual),('Value',c['value'],*e['fields'][1],c['symbol']=='power:PWR_FLAG'),
                    ('Footprint','' if virtual else c['footprint']['library_id'],x,y,True),('Datasheet','',x,y,True)]
        for key,value,fx,fy,hidden in properties:
            text_angle=90 if c.get('rotation',0) in (90,270) else 0
            p=n('property',key,value,n('at',fx,fy,text_angle),n('show_name',Atom('no')),n('do_not_autoplace',Atom('yes')),text_effects())
            if hidden:p.append(n('hide',Atom('yes')))
            s.append(p)
        for num in e['symbol']['pins']:s.append(n('pin',num,uid()))
        s.append(n('instances',n('project',project_name,n('path','/'+root_id,n('reference',c['reference']),n('unit',1)))))
        root.append(s)
    for _,a,b in layout['wires']:
        root.append(n('wire',n('pts',n('xy',*a),n('xy',*b)),n('stroke',n('width',0),n('type',Atom('default'))),uid()))
    for p in layout['junctions']:root.append(n('junction',n('at',*p),n('diameter',0),n('color',0,0,0,0),uid()))
    for name,p in layout['labels']:
        escape=next(v for v in layout['pins'].values() if tuple(round(x*1.27,6) for x in v['escape'])==p)
        angle={(1,0):0,(-1,0):180,(0,-1):90,(0,1):270}[escape['step']]
        global_net=model['nets'][name]['kind']=='power' or name in model.get('external_nets',set())
        label=n('global_label' if global_net else 'label',name,n('at',*p,angle),
                n('effects',n('font',n('size',1,1)),n('justify',Atom('left'),Atom('bottom'))),uid())
        if global_net:label.append(n('shape',Atom('bidirectional')))
        root.append(label)
    for p in layout['no_connects']:root.append(n('no_connect',n('at',*p),uid()))
    root.extend([n('sheet_instances',n('path','/',n('page','1'))),n('embedded_fonts',Atom('no'))])
    return dumps(root)+'\n',layout

def generate(spec_path,output,log=LOG):
    tool=KiCad(log=log)
    host.require(tool,'Synthesis')
    spec=load_spec(spec_path);model=resolve(spec,tool);output=Path(output).resolve()
    if output.exists() or output.with_suffix('.manifest.json').exists() or output.suffix!='.kicad_sch':raise ValueError('Output and manifest must be new native schematic paths')
    native,layout=render(spec,model,output.stem)
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open('x',encoding='utf-8',newline='\n') as stream:stream.write(native)
    report={'schematic':fingerprint(output),'specification':fingerprint(Path(spec_path)),
            'symbols':[{'reference':e['component']['reference'],'library_id':e['symbol']['library_id'],
                        'source':e['symbol']['source'],'pins':e['symbol']['pins'],'virtual':e['virtual']} for e in model['entries']],
            'footprints':model['footprints'],'wire_segments':len(layout['wires']),'junctions':len(layout['junctions']),
            'crossings_without_junctions':layout['crossings_without_junctions'],
            'explicit_no_connects':len(layout['no_connects']),'downstream':model['downstream'],
            'gui_compatibility':'pending_manual_open_confirmation'}
    manifest=output.with_suffix('.manifest.json')
    with manifest.open('x',encoding='utf-8') as stream:json.dump(report,stream,indent=2);stream.write('\n')
    audit(log,{'type':'validation','operation':'schematic_v2_generate','passed':True,**report})
    return report

def compare(spec,netlist,schematic,model):
    """Read exported XML independently of routing coordinates or labels."""
    root=ET.parse(netlist).getroot();tree=parse(Path(schematic).read_text(encoding='utf-8-sig'))
    ids=[]
    def visit(node):
        if node and node[0]=='uuid':UUID(node[1]);ids.append(node[1])
        for v in node:
            if isinstance(v,list):visit(v)
    visit(tree)
    if len(ids)!=len(set(ids)):raise ValueError('Duplicate native UUID')
    native={next(p[2] for p in children(s,'property') if p[1]=='Reference'):s for s in children(tree,'symbol')}
    if len(native)!=len(children(tree,'symbol')) or set(native)!={e['component']['reference'] for e in model['entries']}:
        raise ValueError('Native instance set mismatch')
    for e in model['entries']:
        c=e['component'];s=native[c['reference']]
        properties={p[1]:p[2] for p in children(s,'property')}
        if child(s,'lib_id')[1]!=c['symbol'] or properties['Value']!=c['value'] or set(p[1] for p in children(s,'pin'))!=set(c['pins']):
            raise ValueError('Native symbol identity or pin UUID assignment mismatch')
        project=child(child(s,'instances'),'project');path=child(project,'path')
        if path[1]!='/'+child(tree,'uuid')[1] or child(path,'reference')[1]!=c['reference']:
            raise ValueError('Native instance path/reference mismatch')
    expected={e['component']['reference']:e for e in model['entries'] if not e['virtual']}
    exported={c.get('ref'):c for c in root.findall('components/comp')}
    if len(exported)!=len(root.findall('components/comp')) or set(exported)!=set(expected):raise ValueError('Exported component set mismatch')
    expected_nets={net:set() for net in model['nets']};nc=set();kinds={}
    for ref,e in expected.items():
        c=e['component'];actual=exported[ref];lib=actual.find('libsource')
        if lib is None or (actual.findtext('value'),lib.get('lib')+':'+lib.get('part'),actual.findtext('footprint'))!=(c['value'],c['symbol'],c['footprint']['library_id']):
            raise ValueError('Exported reference/value/library/footprint mismatch: '+ref)
        path=actual.find('sheetpath')
        # Root-sheet XML path is '/', while native instances include the root UUID.
        native_path=child(child(child(native[ref],'instances'),'project'),'path')
        if path is None or path.get('tstamps')!='/' or native_path[1]!='/'+child(tree,'uuid')[1]:raise ValueError('Exported/native root instance path mismatch')
        stamps=actual.findtext('tstamps','').split()
        if stamps!=[child(native[ref],'uuid')[1]]:raise ValueError('Exported schematic identity mismatch')
        parts=[p for p in root.findall('libparts/libpart') if p.get('lib')+':'+p.get('part')==c['symbol']]
        if len(parts)!=1:raise ValueError('Missing/duplicate exported library definition')
        libpins={p.get('num'):(p.get('name',''),p.get('type')) for p in parts[0].findall('pins/pin')}
        if libpins!={num:(pin['name'],pin['electrical_type']) for num,pin in e['symbol']['pins'].items()}:
            raise ValueError('Exported library pin definitions differ from installed source')
        for number,mapping in c['pins'].items():
            key=(ref,number);kinds[key]=e['symbol']['pins'][number]
            if isinstance(mapping,dict):nc.add(key)
            else:expected_nets[mapping].add(key)
    actual_nets={};seen=set();actual_nc=set()
    for net in root.findall('nets/net'):
        name=net.get('name');members=set()
        for node in net.findall('node'):
            key=(node.get('ref'),node.get('pin'))
            if key in seen or key not in kinds:raise ValueError('Duplicate/unexpected exported endpoint')
            seen.add(key);members.add(key);pin=kinds[key]
            # KiCad 10 XML decorates nonempty names with _<number> on this exporter.
            names={pin['name'],pin['name']+'_'+key[1]} if pin['name'] else {''}
            if node.get('pintype','').split('+')[0]!=pin['electrical_type'] or node.get('pinfunction','') not in names:
                raise ValueError('Exported pin name/electrical type mismatch: '+str(key))
        if members & nc:
            if len(members)!=1 or not members<=nc:raise ValueError('Explicit no-connect is electrically connected')
            actual_nc.update(members);continue
        canonical=name[1:] if name and name.startswith('/') else name
        if canonical in actual_nets:raise ValueError('Aliased/duplicate exported net')
        actual_nets[canonical]=members
    expected_nets={k:v for k,v in expected_nets.items() if v}
    if actual_nets!=expected_nets or actual_nc!=nc:raise ValueError(f'Exported endpoint mismatch: expected {expected_nets}, actual {actual_nets}; NC {nc}/{actual_nc}')
    return {'passed':True,'components':len(expected),'pins':len(seen),'nets':{k:sorted(v) for k,v in actual_nets.items()},
            'virtual_connectivity':verify_virtual(tree,model),
            'virtual_symbols_verified_natively':len(model['entries'])-len(expected),
            'explicit_no_connects':sorted(nc),'uuid_instance_paths_verified':True,'netlist':fingerprint(Path(netlist))}

def verify(spec_path,schematic,output_dir,log=LOG):
    tool=KiCad(log=log)
    host.require(tool,'Synthesis')
    spec=load_spec(spec_path);model=resolve(spec,tool);output=Path(output_dir)
    if output.exists():raise ValueError('Verification directory must be new')
    output.mkdir(parents=True)
    # Retain export even when ERC finds real problems.
    error=None;erc=None
    try:erc=tool.erc(schematic,output/'erc.json')
    except Exception as exc:error=exc
    tool.netlist(schematic,output/'netlist.xml')
    connectivity=compare(spec,output/'netlist.xml',schematic,model)
    result={'passed':error is None,'schematic':fingerprint(Path(schematic)),'erc':erc,'erc_error':str(error) if error else None,
            'connectivity':connectivity,'gui_compatibility':'pending_manual_open_confirmation','downstream':model['downstream']}
    (output/'verification.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    audit(log,{'type':'validation','operation':'schematic_v2_verify',**result})
    if error:raise error
    return result
