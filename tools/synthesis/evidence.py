"""Check Codex-reviewed manufacturer claim provenance and library pin consistency.

This validates records, not arbitrary PDF semantics or manufacturer authenticity.
The interpretation/locator review must be performed by Codex or a human.
"""
from pathlib import Path
from tools.kicad_cli.runner import fingerprint

def rail_for(record,part,component,pins):
    """Select the supply assumption that applies to one manufacturer-reviewed part.

    Legacy records give one {nominal,minimum,maximum} for every part. Multi-rail
    records give {'rails': {NET: {...}}} and each powered part names supply_net,
    which must be a net actually connected to one of its power-input pins.
    """
    supply=record['supply_assumption_v']
    powered={m for n,m in component['pins'].items() if isinstance(m,str) and pins[n]['electrical_type']=='power_in'}
    if 'rails' not in supply:
        return supply if powered or part.get('recommended_supply_v') is not None else None
    if not powered:return None
    net=part.get('supply_net')
    if net not in supply['rails']:raise ValueError(f"{part['reference']}: supply_net must name a declared rail")
    if net not in powered:raise ValueError(f"{part['reference']}: supply_net {net} is not on one of its power-input pins")
    return supply['rails'][net]

def check_evidence(circuit,record,root,library):
    components={c['reference']:c for c in circuit['components'] if not c['reference'].startswith('#')}
    parts=record['parts']
    if len(parts)!=len({p['reference'] for p in parts}) or {p['reference'] for p in parts}!=set(components):
        raise ValueError('Evidence must classify every physical component exactly once')
    sources={s['id']:s for s in record['sources']}
    if len(sources)!=len(record['sources']):raise ValueError('Duplicate evidence source')
    for source in sources.values():
        if not source['url'].startswith('https://') or not source['reviewer'].strip() or not source['locator'].strip():
            raise ValueError('Missing manufacturer source provenance')
        file=(Path(root)/source['file']).resolve()
        if not file.is_file() or fingerprint(file)['sha256']!=source['sha256']:
            raise ValueError('Missing or changed datasheet snapshot')
    warnings=[];verified=[]
    for part in parts:
        ref=part['reference'];component=components[ref]
        if part['status']=='unknown':
            if part.get('mpn') is not None:raise ValueError('Unknown product cannot claim an MPN')
            warnings.append(ref+': manufacturer ratings and package fit unverified');continue
        if part['status']!='manufacturer_reviewed' or not part.get('mpn') or part.get('datasheet_id') not in sources:
            raise ValueError('Missing datasheet/MPN for reviewed product')
        pins=library.resolve(component['symbol'])['pins']
        if set(part['pinout'])!=set(pins):raise ValueError('Datasheet pin numbers differ from installed symbol')
        differences=[]
        for num,claim in part['pinout'].items():
            if pins[num]['name'] not in claim['accepted_library_names']:raise ValueError('Datasheet pin name mismatch: '+ref+'.'+num)
            if pins[num]['electrical_type']!=claim['electrical_type']:
                if not claim.get('difference_review'):raise ValueError('Unreviewed datasheet/library electrical-type difference')
                differences.append({'pin':num,'native_type':pins[num]['electrical_type'],'datasheet_type':claim['electrical_type'],
                                    'review':claim['difference_review']})
        supply=rail_for(record,part,component,pins)
        limits=part.get('recommended_supply_v')
        if supply is None:
            # Parts without power-input pins (passives, connectors) need no supply rating check.
            if limits is not None:raise ValueError(f'{ref}: recommended_supply_v given but no supply rail applies')
        elif not 0<supply['minimum']<=supply['nominal']<=supply['maximum'] or not limits or not limits['minimum']<=supply['minimum']<=supply['maximum']<=limits['maximum']:
            raise ValueError(f'Unsuitable supply voltage ratings: {ref}')
        verified.append({'reference':ref,'mpn':part['mpn'],'pin_numbers_and_names_match':True,
                         'electrical_type_differences':differences,'source':sources[part['datasheet_id']]})
    return {'manufacturer_reviewed':verified,'warnings':warnings,'manufacturing_release_allowed':False,
            'interpretation':'Codex-reviewed claims; software checks provenance and consistency, not PDF semantics'}
