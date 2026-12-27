"""Strict topology-independent electrical model resolved against installed libraries."""
from collections import defaultdict
from pathlib import Path
import math
import re
from tools.schematic.generator import _keys, _text
from tools.schematic.sexpr import children, child, parse
from tools.kicad_cli.runner import fingerprint
from .schema import validate_schema


# Two-pin series elements that may feed a derived rail (R / L / ferrite, and series diodes,
# e.g. a hold-up or OR-ing diode feeding a regulator input).
DERIVED_SERIES = ('Device:R', 'Device:L', 'Device:FerriteBead', 'Device:FerriteBead_Small', 'Device:D', 'Device:D_Schottky')


def validate(spec, library, footprint_root, *, hierarchical=False, capacity=256, derived_power=False):
    """capacity (hierarchical only, opt-in above 256): the component and net limit.
    derived_power (opt-in): a power source may also be one pin of a two-pin series R / L / ferrite / diode
    (DERIVED_SERIES) whose other pin sits on a power net that is itself driven by a physical power
    output or a non-derived source, directly or through an acyclic chain of such elements. The
    feeding net, element and chain are reported in the model's 'derived_rails'."""
    if type(capacity) is not int or capacity < 256 or (capacity != 256 and not hierarchical):
        raise ValueError('capacity is an opt-in hierarchical limit of at least 256')
    # Hierarchical callers must additionally validate sheet partition/capacity.
    # Existing v2 single-sheet callers retain their original strict limits.
    if hierarchical:
        from copy import deepcopy
        from .schema import SCHEMA
        schema=deepcopy(SCHEMA)
        schema['properties']['components']['maxItems']=capacity
        schema['properties']['nets']['maxItems']=capacity
        validate_schema(spec,schema)
    else:
        validate_schema(spec)
    _keys(spec, {'schema_version','name','nets','components','power_sources'}, {'description'}, 'v2 circuit')
    if type(spec['schema_version']) is not int or spec['schema_version'] != 2:
        raise ValueError('schema_version must be integer 2')
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,47}', _text(spec['name'],'name')):
        raise ValueError('Invalid project name')
    if 'description' in spec: _text(spec['description'],'description')
    if not isinstance(spec['nets'],list) or not 1 <= len(spec['nets']) <= (capacity if hierarchical else 64):
        raise ValueError('nets must contain 1..64 declarations (hierarchical: 1..capacity)')
    nets = {}
    for net in spec['nets']:
        _keys(net, {'name','kind'}, set(), 'net')
        if not isinstance(net['name'],str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_+-]{0,31}', net['name']):
            raise ValueError('Invalid net name')
        if net['name'] in nets: raise ValueError('Duplicate net')
        if net['kind'] not in ('signal','power'): raise ValueError('Invalid net kind')
        nets[net['name']] = net
    if not isinstance(spec['components'],list) or not 1 <= len(spec['components']) <= (capacity if hierarchical else 40):
        raise ValueError('components must contain 1..40 instances (hierarchical: 1..capacity)')
    refs=set(); entries=[]; endpoints=defaultdict(list); footprint_sources=[]
    for c in spec['components']:
        _keys(c, {'reference','symbol','value','pins','footprint'}, {'at','rotation'}, 'component')
        ref=c['reference']
        if not isinstance(ref,str) or not re.fullmatch(r'(?:[A-Za-z]+|#(?:PWR|FLG))[1-9][0-9]*',ref) or ref.upper() in refs:
            raise ValueError('Invalid/duplicate reference')
        refs.add(ref.upper()); _text(c['value'],'value')
        symbol=library.resolve(c['symbol'])
        if any(p['angle'] not in (0,90,180,270) for p in symbol['pins'].values()):
            raise ValueError('Non-cardinal native pin directions require a layout extension')
        virtual=bool(children(symbol['definition'],'power'))
        if virtual != ref.startswith('#'): raise ValueError('Power symbols require virtual #PWR/#FLG references only')
        pins=c['pins']
        if not isinstance(pins,dict) or set(pins)!=set(symbol['pins']):
            raise ValueError(f'Invalid pins or missing connections: {ref}')
        for number, mapping in pins.items():
            p=symbol['pins'][number]
            if isinstance(mapping,dict):
                _keys(mapping, {'no_connect'}, set(), 'explicit no-connect')
                _text(mapping['no_connect'],'no-connect reason')
                if p['electrical_type'] in ('power_in','power_out') or virtual:
                    raise ValueError(f'Missing power connection: {ref}.{number}')
            elif isinstance(mapping,str) and mapping in nets:
                if p['electrical_type']=='no_connect': raise ValueError('Library NC pin illegally mapped to a net')
                if p['electrical_type'] in ('power_in','power_out') and nets[mapping]['kind']!='power':
                    raise ValueError('Power pin assigned to signal net')
                endpoints[mapping].append((ref,number,p['electrical_type']))
            else: raise ValueError(f'Illegal net mapping: {ref}.{number}')
        if virtual and c['symbol'] != 'power:PWR_FLAG':
            native_value=next(p[2] for p in children(symbol['definition'],'property') if p[1]=='Value')
            if c['value'] != native_value or set(pins.values())!={native_value}:
                raise ValueError('Global power symbol name must equal its assigned net and native value')
        rotation=c.get('rotation',0)
        if type(rotation) is not int or rotation not in (0,90,180,270): raise ValueError('Invalid rotation')
        at=c.get('at')
        if at is not None and (not isinstance(at,list) or len(at)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) or not 25<=v<=limit or abs(v/1.27-round(v/1.27))>1e-6 for v,limit in zip(at,(380,255)))):
            raise ValueError('Invalid A3 grid placement')
        fp=c['footprint']
        if virtual:
            if fp is not None: raise ValueError('Virtual symbol cannot have physical footprint')
        else:
            _keys(fp, {'library_id','pad_to_pin'}, set(), 'footprint')
            fid=fp['library_id']
            if not isinstance(fid,str) or not re.fullmatch(r'[A-Za-z0-9_.+-]+:[A-Za-z0-9_.+-]+',fid): raise ValueError('Invalid footprint ID')
            lib,name=fid.split(':')
            # footprint_root may be one folder or an ordered list (project libraries before installed ones).
            roots=[footprint_root] if isinstance(footprint_root,(str,Path)) else list(footprint_root)
            candidates=[Path(r)/(lib+'.pretty')/(name+'.kicad_mod') for r in roots]
            file=next((f for f in candidates if f.is_file()),candidates[0])
            if not file.is_file(): raise ValueError('Installed footprint missing: '+fid)
            pads=[p[1] for p in children(parse(file.read_text(encoding='utf-8-sig')),'pad') if p[1]]
            # Conservative physical mapping, including explicitly unused symbol pins.
            # KiCad joins pads that share a number (e.g. SOT-223 tab = pin 2, split
            # exposed pads), so repeated numbers are one pin. Pad numbers must still
            # equal symbol pin numbers exactly: KiCad maps pins to pads by number,
            # so a different mapping needs a matching symbol variant, not a remap.
            if set(pads)!=set(pins) or fp['pad_to_pin']!={p:p for p in pins}:
                raise ValueError('Footprint pad-to-symbol-pin mismatch: '+ref)
            footprint_sources.append({'reference':ref,'library_id':fid,'source':fingerprint(file),'pads':pads})
        entries.append({'component':c,'symbol':symbol,'virtual':virtual})
    if not isinstance(spec['power_sources'],list): raise ValueError('power_sources must be an array')
    sources={}; derived={}
    for source in spec['power_sources']:
        _keys(source, {'net','reference','pin','reason'}, set(), 'power source')
        _text(source['reason'],'power source justification')
        net=source['net']
        if not isinstance(net,str) or net not in nets or nets[net]['kind']!='power' or net in sources:
            raise ValueError('Invalid/duplicate power source')
        if (source['reference'],source['pin']) not in [(r,p) for r,p,_ in endpoints[net]]:
            raise ValueError('Power source endpoint not on declared net')
        provider=next(e for e in entries if e['component']['reference']==source['reference'])
        physical=not provider['virtual'] and (provider['component']['symbol'].startswith(('Connector:','Connector_Generic:')) or provider['symbol']['pins'][source['pin']]['electrical_type']=='power_out')
        if not physical:
            pins=provider['component']['pins']
            if not (derived_power and provider['component']['symbol'] in DERIVED_SERIES and len(pins)==2):
                raise ValueError('Power source must be a real connector endpoint or physical power output')
            other=next(v for k,v in pins.items() if k!=source['pin'])
            if not isinstance(other,str) or other==net or nets[other]['kind']!='power':
                raise ValueError('Derived rail must be fed through its series element from another power net: '+net)
            derived[net]={'from':other,'reference':source['reference'],'symbol':provider['component']['symbol']}
        sources[net]=source
    symbol_of={e['component']['reference']:e['component']['symbol'] for e in entries}
    def physically_driven(net):
        # A non-derived declared source, or a real (non-flag) power output on the net.
        return (net in sources and net not in derived) or any(
            t=='power_out' and symbol_of[r]!='power:PWR_FLAG' for r,_,t in endpoints[net])
    chains={}
    for net in derived:
        chain=[net]; current=net
        while True:
            feed=derived[current]['from']
            if feed in chain: raise ValueError('Cyclic derived power rail: '+' -> '.join(chain+[feed]))
            chain.append(feed)
            if physically_driven(feed): break
            if feed not in derived: raise ValueError('Derived power rail has no driven root: '+net)
            current=feed
        chains[net]={**derived[net],'chain':chain}
    for net in nets:
        members=endpoints[net]
        if len(members)<2: raise ValueError('Missing connections on net '+net)
        kinds=[t for _,_,t in members]
        drivers=[t for t in kinds if t in ('output','power_out')]
        if len(drivers)>1: raise ValueError('Pin-type conflict: multiple push-pull/power outputs on '+net)
        if 'power_in' in kinds and 'power_out' not in kinds: raise ValueError('Undriven power-input net '+net)
        flags=[r for r,_,_ in members if next(e for e in entries if e['component']['reference']==r)['component']['symbol']=='power:PWR_FLAG']
        if flags and net not in sources: raise ValueError('PWR_FLAG needs an explicit real supply/source justification: '+net)
        if nets[net]['kind']=='power' and any(t in ('output','tri_state') for t in kinds):
            raise ValueError('Signal output illegally connected to supply rail '+net)
    return {'entries':entries,'nets':nets,'endpoints':dict(endpoints),'footprints':footprint_sources,'derived_rails':chains,
            'downstream':{'pcb_generation_supported':False,'routing_supported':False,'approval_required':True,
                          'blockers':['Schema-v2 PCB adapter, virtual/NC handling and independent parity qualification are not implemented.',
                                      'Physical placement, package fit and routing must be reviewed after explicit human approval.']}}
