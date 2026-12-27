"""Published JSON Schemas plus a dependency-free validator for the subset used here."""
import json
from pathlib import Path
import math
import re


def obj(properties,required=None):
    return {"type":"object","properties":properties,"required":list(properties) if required is None else required,"additionalProperties":False}


TEXT={"type":"string","minLength":1}
NUMBER={"type":"number"}
CLAIM=obj({"value":{},"unit":{"type":"string"},"status":{"enum":["verified","assumed","unknown"]},
           "evidence_ids":{"type":"array","items":TEXT},"uncertainty":TEXT})
REQUIREMENTS_SCHEMA=obj({
    "supply":obj({"nominal_v":CLAIM,"minimum_v":CLAIM,"maximum_v":CLAIM}),
    "current":obj({"target_a":CLAIM,"maximum_operating_a":CLAIM,"maximum_fault_a":CLAIM}),
    "interfaces":{"type":"array","items":obj({"name":TEXT,"kind":TEXT,"pins":{"type":"object","additionalProperties":TEXT},"claim":CLAIM})},
    "safety":obj({"low_voltage_only":{"type":"boolean"},"medical_or_life_safety":{"type":"boolean"},
                   "mains_or_battery_charging":{"type":"boolean"},"temperature_c":CLAIM,"limits":{"type":"array","items":TEXT}}),
    "manufacturing":obj({"board_size_mm":{"type":"array","items":NUMBER,"minItems":2,"maxItems":2},
                         "copper_layers":{"type":"integer"},"minimum_clearance_mm":NUMBER,
                         "release_requested":{"type":"boolean"},"constraints":{"type":"array","items":TEXT}})
})
EVIDENCE=obj({"id":TEXT,"kind":{"enum":["engineering_assumption","user_statement","manufacturer_datasheet"]},
              "uri":TEXT,"locator":TEXT,"summary":TEXT,"reviewed_by":TEXT,
              "local_file":{"type":["string","null"]},"sha256":{"type":["string","null"]},
              "mpn":{"type":["string","null"]}})
COMPONENT=obj({"reference":TEXT,"role":{"enum":["power_connector","current_limiting_resistor","indicator_led","other"]},
               "mpn":CLAIM,"datasheet_id":{"type":["string","null"]},
               "pin_functions":{"type":"object","additionalProperties":{"type":"string"}},
               "datasheet_pinout":CLAIM,
               "ratings":obj({"maximum_voltage_v":CLAIM,"maximum_current_a":CLAIM,"rated_power_w":CLAIM}),
               "package_dimensions_mm":CLAIM})
PLAN_SCHEMA=obj({"schema_version":{"type":"integer","enum":[1]},"plan_id":{"type":"string","pattern":"^[A-Za-z][A-Za-z0-9_-]{0,47}$"},
    "prompt":TEXT,"interpretation":obj({"author":{"enum":["Codex"]},"method":{"enum":["codex_authored"]},"rationale":TEXT}),
    "purpose":{"enum":["assumed_demo","verified_product"]},"requirements":REQUIREMENTS_SCHEMA,
    "architecture":obj({"kind":TEXT,"description":TEXT,"decisions":{"type":"array","items":TEXT}}),
    "components":{"type":"array","items":COMPONENT,"minItems":1},
    "circuit":{"type":"object"},"pcb":{"type":"object"},"routing":{"type":"object"},
    "led_calculation":obj({"resistor_reference":TEXT,"led_reference":TEXT,"resistance_ohm":CLAIM,
        "resistor_tolerance_fraction":CLAIM,"led_vf_nominal_v":CLAIM,"led_vf_minimum_v":CLAIM,
        "led_vf_maximum_v":CLAIM,"resistor_power_requirement_w":CLAIM,"derating_fraction":CLAIM}),
    "evidence":{"type":"array","items":EVIDENCE,"minItems":1},
    "unresolved":{"type":"array","items":obj({"issue":TEXT,"blocks_generation":{"type":"boolean"},"resolution":TEXT})}
})


def validate(data,schema=PLAN_SCHEMA,path="plan"):
    types={"object":lambda v:isinstance(v,dict),"array":lambda v:isinstance(v,list),
           "number":lambda v:type(v) in (float,int) and math.isfinite(v),"integer":lambda v:type(v) is int,
           "string":lambda v:isinstance(v,str),"boolean":lambda v:type(v) is bool,"null":lambda v:v is None}
    kind=schema.get("type")
    if kind and not any(types[k](data) for k in ([kind] if isinstance(kind,str) else kind)):
        raise ValueError(f"{path}: expected {kind}")
    if "enum" in schema and data not in schema["enum"]:
        raise ValueError(f"{path}: unsupported enumeration value")
    if isinstance(data,dict):
        missing=set(schema.get("required",[]))-set(data)
        if missing:raise ValueError(f"{path}: missing {sorted(missing)}")
        properties=schema.get("properties",{})
        for key,value in data.items():
            if key in properties:validate(value,properties[key],path+"."+key)
            elif schema.get("additionalProperties") is False:raise ValueError(f"{path}: unknown field {key}")
            elif isinstance(schema.get("additionalProperties"),dict):validate(value,schema["additionalProperties"],path+"."+key)
    if isinstance(data,list):
        if len(data)<schema.get("minItems",0) or len(data)>schema.get("maxItems",float("inf")):
            raise ValueError(f"{path}: invalid array length")
        for i,value in enumerate(data):validate(value,schema.get("items",{}),f"{path}[{i}]")
    if isinstance(data,str):
        if len(data)<schema.get("minLength",0) or ("pattern" in schema and not re.fullmatch(schema["pattern"],data)):
            raise ValueError(f"{path}: invalid text")


if __name__=="__main__":
    root=Path("schemas");root.mkdir(exist_ok=True)
    for name,schema in (("engineering-plan",PLAN_SCHEMA),("requirements",REQUIREMENTS_SCHEMA)):
        target=root/(name+".schema.json")
        with target.open("x",encoding="utf-8") as stream:
            json.dump({"$schema":"https://json-schema.org/draft/2020-12/schema","title":name,**schema},stream,indent=2)
            stream.write("\n")
