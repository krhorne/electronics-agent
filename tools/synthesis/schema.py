"""Published schema; domain validation in model.py also resolves real library pins."""
import json
from pathlib import Path

def obj(properties,required=None):
    return {'type':'object','properties':properties,'required':list(properties) if required is None else required,'additionalProperties':False}

STRING={'type':'string','minLength':1}
MAPPING={'anyOf':[STRING,obj({'no_connect':STRING})]}
FOOTPRINT={'anyOf':[{'type':'null'},obj({'library_id':STRING,'pad_to_pin':{'type':'object','additionalProperties':STRING}})]}
COMPONENT=obj({'reference':STRING,'symbol':STRING,'value':STRING,'pins':{'type':'object','minProperties':1,'additionalProperties':MAPPING},
               'footprint':FOOTPRINT,'at':{'type':'array','minItems':2,'maxItems':2,'items':{'type':'number'}},
               'rotation':{'type':'integer','enum':[0,90,180,270]}},['reference','symbol','value','pins','footprint'])
SCHEMA={'$schema':'https://json-schema.org/draft/2020-12/schema','title':'Phase 3B native circuit specification v2',
        **obj({'schema_version':{'type':'integer','const':2},'name':STRING,'description':STRING,
               'nets':{'type':'array','minItems':1,'maxItems':64,'items':obj({'name':STRING,'kind':{'enum':['signal','power']}})},
               'components':{'type':'array','minItems':1,'maxItems':40,'items':COMPONENT},
               'power_sources':{'type':'array','items':obj({'net':STRING,'reference':STRING,'pin':STRING,'reason':STRING})}},
              ['schema_version','name','nets','components','power_sources'])}

def validate_schema(value,schema=SCHEMA,path='circuit'):
    """Validate exactly the keywords used above; not a general JSON Schema library."""
    from tools.planning.schema import validate
    if 'anyOf' in schema:
        for choice in schema['anyOf']:
            try:validate_schema(value,choice,path);return
            except ValueError:pass
        raise ValueError(path+': does not match allowed schema alternatives')
    # Reuse type/enum checks without allowing its recursive walker to skip anyOf.
    validate(value,{k:v for k,v in schema.items() if k not in ('properties','items','additionalProperties','required')},path)
    if 'const' in schema and value!=schema['const']:raise ValueError(path+': invalid constant')
    if isinstance(value,dict):
        if len(value)<schema.get('minProperties',0):raise ValueError(path+': empty mapping')
        if set(schema.get('required',[]))-set(value):raise ValueError(path+': missing fields')
        for key,item in value.items():
            sub=schema.get('properties',{}).get(key,schema.get('additionalProperties',{}))
            if sub is False:raise ValueError(path+': unknown field '+key)
            if isinstance(sub,dict):validate_schema(item,sub,path+'.'+key)
    if isinstance(value,list):
        for index,item in enumerate(value):validate_schema(item,schema.get('items',{}),path+'.'+str(index))

if __name__=='__main__':
    target=Path('schemas/circuit-v2.schema.json')
    with target.open('x',encoding='utf-8') as stream:json.dump(SCHEMA,stream,indent=2);stream.write('\n')
