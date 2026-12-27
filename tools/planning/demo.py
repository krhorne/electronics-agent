"""Explicit Codex-authored example plan. This is NOT natural-language parsing."""
import json
from pathlib import Path


def claim(value,unit="",status="assumed",uncertainty="Engineering assumption or design requirement; not a verified product rating"):
    return {"value":value,"unit":unit,"status":status,"evidence_ids":[] if status=="unknown" else ["A1"],"uncertainty":uncertainty}


def demo():
    unknown=lambda unit="":claim(None,unit,"unknown","No manufacturer part/datasheet selected; must be verified before procurement or release")
    circuit={"schema_version":1,"name":"phase3a_led5v","description":"Fresh assumed 5 V, 3 mA LED indicator engineering experiment",
        "supply_voltage_v":5.0,"nets":["VCC_5V","LED_A","GND"],"components":[
        {"symbol":"Connector_Generic:Conn_01x02","reference":"J1","value":"5V_IN","pins":{"1":"VCC_5V","2":"GND"}},
        {"symbol":"Device:R","reference":"R1","value":"1k","pins":{"1":"VCC_5V","2":"LED_A"}},
        {"symbol":"Device:LED","reference":"D1","value":"LED","pins":{"1":"GND","2":"LED_A"}}],
        "notes":["No product ratings/MPNs verified. Supply 4.75..5.25 V, LED Vf 1.8..2.2 V and resistor ±5% are explicit assumptions.",
                 "Only a native engineering experiment is proposed; no ordering, fabrication release or upload authorized."]}
    components=[]
    for ref,role,pins in (("J1","power_connector",{"1":"Pin_1","2":"Pin_2"}),
                          ("R1","current_limiting_resistor",{"1":"","2":""}),("D1","indicator_led",{"1":"K","2":"A"})):
        components.append({"reference":ref,"role":role,"mpn":unknown(),"datasheet_id":None,"pin_functions":pins,
            "datasheet_pinout":unknown(),"ratings":{"maximum_voltage_v":unknown("V"),"maximum_current_a":unknown("A"),"rated_power_w":unknown("W")},
            "package_dimensions_mm":unknown("mm")})
    footprints={}
    for ref,library,placement in (("J1","Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",[55,60,0]),
         ("R1","Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal",[62,57.5,0]),("D1","LED_THT:LED_D5.0mm",[80,62,0])):
        footprints[ref]={"library_id":library,"pad_to_pin":{"1":"1","2":"2"},
                         "pad_nets":next(c["pins"] for c in circuit["components"] if c["reference"]==ref),"placement_mm":placement}
    return {"schema_version":1,"plan_id":"phase3a_led5v", "prompt":"Design a fresh, simple 5 V LED indicator board with a 2-pin connector and fixed resistor. Document assumed LED forward voltage and current; do not claim verified product ratings.",
        "interpretation":{"author":"Codex","method":"codex_authored","rationale":"Codex chose a regulated low-voltage series LED architecture, tolerance assumptions, 1 kohm resistor and generic installed THT packages; no Python natural-language parser made these decisions."},
        "purpose":"assumed_demo", "requirements":{
          "supply":{"nominal_v":claim(5.0,"V"),"minimum_v":claim(4.75,"V"),"maximum_v":claim(5.25,"V")},
          "current":{"target_a":claim(.003,"A"),"maximum_operating_a":claim(.004,"A"),"maximum_fault_a":claim(.006,"A")},
          "interfaces":[{"name":"power_in","kind":"dc_power_2pin","pins":{"1":"VCC_5V","2":"GND"},"claim":claim("Regulated DC only; pin 1 positive, pin 2 return")}],
          "safety":{"low_voltage_only":True,"medical_or_life_safety":False,"mains_or_battery_charging":False,"temperature_c":claim([10,40],"degC"),
                    "limits":["No reverse-polarity or surge protection; operate only from the assumed regulated supply.","No safety, EMC, certification or product-current-rating claim."]},
          "manufacturing":{"board_size_mm":[40,25],"copper_layers":2,"minimum_clearance_mm":.25,"release_requested":False,
                           "constraints":["Through-hole geometry experiment only; physical packages and polarity markings are not manufacturer-verified.","No fabrication exports, purchasing or upload."]}},
        "architecture":{"kind":"series_led_indicator","description":"J1.1 supplies R1 (1 kohm); R1 feeds D1 anode pin 2; D1 cathode pin 1 returns to J1.2. No active devices or firmware.",
                        "decisions":["Choose 1 kohm for 3 mA nominal using assumed Vf=2 V.","Assume ±5% supply, LED Vf=1.8..2.2 V and ±5% resistor tolerance for bounds.",
                                     "Require a future resistor rated at least 0.125 W, with a 50% derating allowance; no specific resistor is selected.",
                                     "Use real installed symbol and footprint geometry, with pad number equal to symbol pin number.",
                                     "Request approval for schematic, rectangular two-layer PCB and F.Cu routing as an engineering experiment only."]},
        "components":components,"circuit":circuit,
        "pcb":{"origin_mm":[50,50],"size_mm":[40,25],"thickness_mm":1.6,"edge_clearance_mm":.5,"footprint_gap_mm":.5,"copper_layers":2,"footprints":footprints},
        "routing":{"trace_width_mm":.3,"clearance_mm":.25,"edge_clearance_mm":.5,"bend_penalty_mm":.25,"extra_keepouts_mm":[]},
        "led_calculation":{"resistor_reference":"R1","led_reference":"D1","resistance_ohm":claim(1000,"ohm"),"resistor_tolerance_fraction":claim(.05,"fraction"),
          "led_vf_nominal_v":claim(2.0,"V"),"led_vf_minimum_v":claim(1.8,"V"),"led_vf_maximum_v":claim(2.2,"V"),
          "resistor_power_requirement_w":claim(.125,"W"),"derating_fraction":claim(.5,"fraction")},
        "evidence":[{"id":"A1","kind":"engineering_assumption","uri":"assumption:phase3a_led5v","locator":"Codex interpretation of this user's demonstration request",
                     "summary":"All electrical numbers are assumptions/requirements. Installed library geometry will be resolved separately. No MPN, datasheet rating, price or availability is asserted.",
                     "reviewed_by":"Codex","local_file":None,"sha256":None,"mpn":None}],
        "unresolved":[{"issue":"No manufacturer LED, resistor or connector selected; ratings, package body fit and datasheet pinouts remain unverified.","blocks_generation":False,"resolution":"Permit only explicitly approved assumed-demo generation. Require manufacturer evidence for verified-product plans."},
                      {"issue":"Actual LED brightness, supply fault behavior, temperature range and reverse-polarity tolerance are untested.","blocks_generation":False,"resolution":"Physical testing and part selection are later work; no release authorization."}]}


if __name__=="__main__":
    root=Path("projects/phase3a_led5v");root.mkdir(exist_ok=True)
    with (root/"plan.json").open("x",encoding="utf-8") as stream:
        json.dump(demo(),stream,indent=2);stream.write("\n")
