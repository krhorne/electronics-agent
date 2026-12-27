"""Interpretation is authored by Codex; this module validates, calculates and gates."""
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path

from tools.kicad_cli import KiCad,host
from tools.kicad_cli.runner import audit,fingerprint
from tools.schematic.generator import load_spec,validate_spec,generate as generate_schematic
from tools.schematic.library import Library
from tools.schematic.sexpr import parse,children,child
from .schema import validate

LOG="logs/phase3a.jsonl"


def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def calculate(plan):
    def number(claim,label):
        value=claim["value"]
        if type(value) not in (int,float) or not math.isfinite(value):raise ValueError(f"Missing numeric {label}")
        return value
    req=plan["requirements"]; calc=plan["led_calculation"]
    for item,unit in [(c,"V") for c in req["supply"].values()]+[(c,"A") for c in req["current"].values()]+[(calc[k],u) for k,u in
        (("resistance_ohm","ohm"),("resistor_tolerance_fraction","fraction"),("led_vf_nominal_v","V"),("led_vf_minimum_v","V"),("led_vf_maximum_v","V"),("resistor_power_requirement_w","W"),("derating_fraction","fraction"))]:
        if item["unit"]!=unit:raise ValueError(f"Contradictory calculation unit; expected {unit}")
        number(item,unit)
    lo,nom,hi=[number(req["supply"][key],key) for key in ("minimum_v","nominal_v","maximum_v")]
    vflo,vf,vfhi=[number(calc[key],key) for key in ("led_vf_minimum_v","led_vf_nominal_v","led_vf_maximum_v")]
    r=number(calc["resistance_ohm"],"resistance")
    tolerance=number(calc["resistor_tolerance_fraction"],"tolerance")
    power=number(calc["resistor_power_requirement_w"],"power requirement")
    derating=number(calc["derating_fraction"],"derating")
    if not 0<lo<=nom<=hi or not 0<=vflo<=vf<=vfhi<lo or r<=0 or not 0<=tolerance<1 or power<=0 or not 0<derating<=1:
        raise ValueError("Contradictory voltage/resistor calculation bounds")
    rmin,rmax=r*(1-tolerance),r*(1+tolerance)
    worst=(hi-vflo)/rmin; fault=hi/rmin
    return {"resistor_ohm":r,"resistor_minimum_ohm":rmin,"resistor_maximum_ohm":rmax,
            "nominal_current_a":(nom-vf)/r,"minimum_current_a":(lo-vfhi)/rmax,"maximum_operating_current_a":worst,
            "shorted_led_fault_current_a":fault,"nominal_resistor_power_w":(nom-vf)**2/r,
            "maximum_operating_resistor_power_w":(hi-vflo)**2/rmin,"shorted_led_resistor_power_w":hi**2/rmin,
            "allowed_derated_power_w":power*derating,"fault_power_margin_w":power*derating-hi**2/rmin,
            "minimum_led_voltage_headroom_v":lo-vfhi,
            "basis":"Conditional on declared supply, LED drop, resistor tolerance and power assumptions; not product ratings"}


def assess(path,library=None):
    path=Path(path).resolve();plan=load_spec(path);validate(plan)
    blockers=[];warnings=[];sources=[]
    tool=KiCad(log=LOG)
    try:host.require(tool,"Backend")
    except ValueError as exc:blockers.append(str(exc))
    library=library or Library(host.share(tool.executable)/"symbols")
    evidence={e["id"]:e for e in plan["evidence"]}
    if len(evidence)!=len(plan["evidence"]):raise ValueError("Duplicate evidence IDs")
    def claims(item,location="plan"):
        if type(item) is float and not math.isfinite(item):raise ValueError(f"Nonfinite value: {location}")
        if isinstance(item,dict):
            if set(("value","status","evidence_ids","uncertainty")).issubset(item):
                if item["status"]=="unknown" and item["value"] is not None:raise ValueError(f"Unknown claim has a value: {location}")
                if item["status"]!="unknown" and item["value"] is None:raise ValueError(f"Non-unknown claim lacks value: {location}")
                if item["status"]!="unknown" and not item["evidence_ids"]:raise ValueError(f"Claim has no evidence/assumption record: {location}")
                for identity in item["evidence_ids"]:
                    if identity not in evidence:raise ValueError(f"Missing claim evidence: {identity}")
                    if item["status"]=="verified" and evidence[identity]["kind"]=="engineering_assumption":
                        raise ValueError("Engineering assumptions cannot substantiate verified claims")
            for key,value in item.items():claims(value,location+"."+key)
        elif isinstance(item,list):
            for value in item:claims(value,location+"[]")
    claims(plan)
    for e in evidence.values():
        if e["kind"]=="manufacturer_datasheet":
            if not e["uri"].startswith("https://") or not e["local_file"] or not e["sha256"] or not e["mpn"]:
                blockers.append(f"Datasheet evidence {e['id']} lacks authoritative URL/local snapshot/hash/MPN")
            else:
                file=(path.parent/e["local_file"]).resolve()
                if not file.is_file() or fingerprint(file)["sha256"]!=e["sha256"]:blockers.append(f"Datasheet snapshot missing/changed: {e['id']}")
                else:sources.append(fingerprint(file))
    req=plan["requirements"]; architecture=plan["architecture"]
    if architecture["kind"]!="series_led_indicator":blockers.append("Emitter extension required: only series_led_indicator topology is implemented")
    if req["safety"]["medical_or_life_safety"] or req["safety"]["mains_or_battery_charging"] or not req["safety"]["low_voltage_only"]:
        blockers.append("Safety extension/review required: mains, medical/life-safety or charging designs unsupported")
    if req["manufacturing"]["release_requested"]:blockers.append("Manufacturing release is not implemented or authorized")
    if len(req["interfaces"])!=1 or req["interfaces"][0]["kind"]!="dc_power_2pin":
        blockers.append("Interface extension required: only one two-pin DC supply interface is supported by this emitter")
    calculation=calculate(plan)
    if req["supply"]["nominal_v"]["value"]!=5 or req["supply"]["minimum_v"]["value"]<4.5 or req["supply"]["maximum_v"]["value"]>5.5:
        blockers.append("Qualification extension required: emitter is qualified for a nominal 5 V, 4.5..5.5 V supply envelope")
    for key,result in (("maximum_operating_a","maximum_operating_current_a"),("maximum_fault_a","shorted_led_fault_current_a")):
        value=req["current"][key]["value"]
        if type(value) not in (int,float) or value<=0 or calculation[result]>value:
            blockers.append(f"Calculated {result} exceeds declared {key}")
    if calculation["fault_power_margin_w"]<0:blockers.append("Resistor derated power is insufficient for the declared fault case")
    if abs(calculation["nominal_current_a"]-req["current"]["target_a"]["value"])>1e-9:blockers.append("Target current contradicts selected resistor/LED assumptions")
    if req["current"]["maximum_fault_a"]["value"]>.02:blockers.append("Current qualification extension required above 20 mA fault limit")
    temperature=req["safety"]["temperature_c"]["value"]
    if req["safety"]["temperature_c"]["unit"]!="degC" or not isinstance(temperature,list) or len(temperature)!=2 or any(type(v) not in (int,float) for v in temperature) or not 0<=temperature[0]<=temperature[1]<=50:
        blockers.append("Thermal qualification extension required outside an explicit 0..50 degC assumption envelope")
    if req["manufacturing"]["minimum_clearance_mm"]<=0:blockers.append("Manufacturing clearance must be positive")
    if req["manufacturing"]["board_size_mm"]!=plan["pcb"].get("size_mm") or req["manufacturing"]["copper_layers"]!=plan["pcb"].get("copper_layers"):
        blockers.append("Manufacturing requirements contradict PCB settings")
    try:validate_spec(plan["circuit"],library)
    except (ValueError,OSError) as exc:blockers.append("Schematic capability/specification: "+str(exc))
    if plan["circuit"].get("supply_voltage_v")!=req["supply"]["nominal_v"]["value"]:
        blockers.append("Circuit supply voltage contradicts the engineering requirement")
    circuits={c["reference"]:c for c in plan["circuit"].get("components",[])}
    components={c["reference"]:c for c in plan["components"]}
    if len(components)!=len(plan["components"]) or set(components)!=set(circuits):raise ValueError("Component-review references contradict circuit")
    roles={c["role"]:c["reference"] for c in plan["components"]}
    expected_roles={"power_connector","current_limiting_resistor","indicator_led"}
    if len(components)!=3 or set(roles)!=expected_roles:
        blockers.append("Emitter extension required: exactly one connector, fixed resistor and LED are supported")
    library_records=[]
    for ref,c in components.items():
        circuit=circuits[ref]
        try:
            resolved=library.resolve(circuit["symbol"])
            pins={number:pin["name"] for number,pin in resolved["pins"].items()}
            if pins!=c["pin_functions"]:blockers.append(f"Contradictory installed symbol pin functions: {ref}")
            library_records.append({"reference":ref,"library_id":circuit["symbol"],"pins":resolved["pins"],"source":resolved["source"]})
        except (ValueError,OSError) as exc:blockers.append(f"Unsupported installed symbol {ref}: {exc}")
        datasheet=evidence.get(c["datasheet_id"])
        if c["mpn"]["value"] is not None and (not datasheet or datasheet["kind"]!="manufacturer_datasheet" or datasheet["mpn"]!=c["mpn"]["value"] or c["datasheet_id"] not in c["mpn"]["evidence_ids"]):
            blockers.append(f"Unsubstantiated manufacturer part number: {ref}")
        for label,claim in {**c["ratings"],"datasheet_pinout":c["datasheet_pinout"],"package_dimensions_mm":c["package_dimensions_mm"]}.items():
            if claim["status"]=="verified" and (not datasheet or datasheet["kind"]!="manufacturer_datasheet" or c["datasheet_id"] not in claim["evidence_ids"]):
                blockers.append(f"Verified product claim lacks manufacturer evidence ({label}): {ref}")
        if plan["purpose"]=="verified_product":
            if c["mpn"]["status"]!="verified" or not datasheet or datasheet["kind"]!="manufacturer_datasheet" or datasheet["mpn"]!=c["mpn"]["value"]:
                blockers.append(f"Missing verified MPN/manufacturer datasheet: {ref}")
            for key,claim in {**c["ratings"],"package_dimensions_mm":c["package_dimensions_mm"]}.items():
                if claim["status"]!="verified" or c["datasheet_id"] not in claim["evidence_ids"]:
                    blockers.append(f"Missing datasheet-backed {key}: {ref}")
            pinout=c["datasheet_pinout"]
            if pinout["status"]!="verified" or c["datasheet_id"] not in pinout["evidence_ids"] or pinout["value"]!=c["pin_functions"]:
                blockers.append(f"Missing/contradictory datasheet pinout: {ref}")
        else:
            warnings.append(f"{ref}: generic library package only; MPN, datasheet pinout, physical dimensions and ratings are not product-verified")
        ratings=c["ratings"]
        for key,demand in (("maximum_voltage_v",req["supply"]["maximum_v"]["value"]),("maximum_current_a",calculation["shorted_led_fault_current_a"])):
            value=ratings[key]["value"]
            if value is not None and (type(value) not in (float,int) or value<demand):blockers.append(f"Unsuitable {key} for supply/fault demand: {ref}")
        value=ratings["rated_power_w"]["value"]
        if value is not None and (type(value) not in (float,int) or value<=0):blockers.append(f"Invalid resistor/component power rating: {ref}")
        elif c["role"]=="current_limiting_resistor" and value is not None and value*plan["led_calculation"]["derating_fraction"]["value"]<calculation["shorted_led_resistor_power_w"]:
            blockers.append(f"Unsuitable resistor power rating: {ref}")
    if set(roles)==expected_roles and len(components)==3:
        j,r,d=[circuits[roles[role]] for role in ("power_connector","current_limiting_resistor","indicator_led")]
        if (j["symbol"],r["symbol"],d["symbol"])!=("Connector_Generic:Conn_01x02","Device:R","Device:LED"):
            blockers.append("Topology qualification extension required for different connector/resistor/LED symbols")
        if not (j["pins"].get("1")==r["pins"].get("1") and r["pins"].get("2")==d["pins"].get("2") and d["pins"].get("1")==j["pins"].get("2") and len(set(j["pins"].values())|set(r["pins"].values()))==3):
            blockers.append("Contradictory LED polarity/series pin assignments")
        if req["interfaces"] and req["interfaces"][0]["pins"]!=j["pins"]:blockers.append("Interface pin assignments contradict connector")
        if plan["led_calculation"]["resistor_reference"]!=r["reference"] or plan["led_calculation"]["led_reference"]!=d["reference"]:
            blockers.append("Calculation references contradict selected topology")
        # Value spelling is deliberately narrow; no implicit engineering-unit parser.
        if r["value"] not in (format(calculation["resistor_ohm"],"g"),"1k" if calculation["resistor_ohm"]==1000 else ""):
            blockers.append("Circuit resistor value contradicts calculated resistance or needs explicit unit support")
    footprint_records=[]
    mappings=plan["pcb"].get("footprints",{})
    if set(mappings)!=set(circuits):blockers.append("PCB footprint mappings must cover every component")
    fp_root=host.share(tool.executable)/"footprints"
    boxes=[]
    for ref,mapping in mappings.items():
        try:
            lib,name=mapping["library_id"].split(":")
            if any(c in lib+name for c in ('/','\\')):raise ValueError("Unsafe footprint identifier")
            file=fp_root/(lib+".pretty")/(name+".kicad_mod")
            tree=parse(file.read_text(encoding="utf-8-sig"))
            pads=children(tree,"pad");numbers=[pad[1] for pad in pads]
            pinmap=circuits[ref]["pins"]
            if len(numbers)!=len(set(numbers)) or set(numbers)!=set(pinmap) or mapping["pad_to_pin"]!={pin:pin for pin in pinmap} or mapping["pad_nets"]!=pinmap:
                raise ValueError("Footprint-pad-to-symbol-pin/net mapping mismatch")
            dimensions={pad[1]:{"at_mm":[float(x) for x in child(pad,"at")[1:3]],"size_mm":[float(x) for x in child(pad,"size")[1:3]],"drill_mm":float(child(pad,"drill")[1])} for pad in pads}
            fab=[]
            for graphic in tree:
                if not isinstance(graphic,list) or not children(graphic,"layer") or child(graphic,"layer")[1]!="F.Fab":continue
                if graphic[0] in ("fp_line","fp_rect"):
                    fab.extend([[float(v) for v in child(graphic,k)[1:3]] for k in ("start","end")])
                elif graphic[0]=="fp_circle":
                    center=[float(v) for v in child(graphic,"center")[1:3]];end=[float(v) for v in child(graphic,"end")[1:3]]
                    radius=math.dist(center,end);fab.extend([[center[0]-radius,center[1]-radius],[center[0]+radius,center[1]+radius]])
            body=[max(p[i] for p in fab)-min(p[i] for p in fab) for i in (0,1)] if fab else None
            package=components[ref]["package_dimensions_mm"]
            if package["value"] is not None:
                mechanical=package["value"]
                if not isinstance(mechanical,dict) or any(type(mechanical.get(k)) not in (int,float) for k in ("pin_pitch_mm","body_x_mm","body_y_mm")) or len(dimensions)!=2 or body is None:
                    blockers.append(f"Mechanical verification extension required: {ref}")
                else:
                    pitch=math.dist(dimensions["1"]["at_mm"],dimensions["2"]["at_mm"])
                    if abs(pitch-mechanical["pin_pitch_mm"])>.05:blockers.append(f"Datasheet pin pitch does not match installed footprint: {ref}")
                    if any(abs(a-b)>.15 for a,b in zip(body,[mechanical["body_x_mm"],mechanical["body_y_mm"]])):blockers.append(f"Declared body dimensions differ from supported F.Fab nominal envelope: {ref}")
            placement=mapping["placement_mm"]
            if len(placement)!=3 or placement[2]!=0:raise ValueError("Routing supports only unrotated front-side footprints")
            points=[]
            for graphic in tree:
                if isinstance(graphic,list) and children(graphic,"layer") and child(graphic,"layer")[1]=="F.CrtYd":
                    for tag in ("start","end"):
                        if children(graphic,tag):points.append([float(x) for x in child(graphic,tag)[1:3]])
            if not points:raise ValueError("Missing supported courtyard geometry")
            box=[min(p[0] for p in points)+placement[0],min(p[1] for p in points)+placement[1],max(p[0] for p in points)+placement[0],max(p[1] for p in points)+placement[1]]
            boxes.append((ref,box))
            footprint_records.append({"reference":ref,"library_id":mapping["library_id"],"source":fingerprint(file),"pads":dimensions,"supported_fab_envelope_mm":body,
                                      "courtyard_bounds_mm":box,"status":"installed_library_geometry_only","uncertainty":"Not a manufacturer package/polarity verification"})
        except (ValueError,OSError,KeyError,TypeError) as exc:blockers.append(f"Footprint/capability {ref}: {exc}")
    board=plan["pcb"]
    if set(board)!={"origin_mm","size_mm","thickness_mm","edge_clearance_mm","footprint_gap_mm","copper_layers","footprints"}:
        blockers.append("PCB settings need the documented Stage 1 fields only")
    if board.get("copper_layers")!=2 or len(board.get("size_mm",[]))!=2 or any(not 10<=v<=300 for v in board.get("size_mm",[])):
        blockers.append("PCB extension required: rectangular two-layer board, dimensions 10..300 mm")
    try:
        x,y=board["origin_mm"];w,h=board["size_mm"];margin=board["edge_clearance_mm"]
        if margin<.5 or board["footprint_gap_mm"]<=0 or board["thickness_mm"]<=0:raise ValueError("Invalid board margins/thickness")
        for ref,b in boxes:
            if b[0]<x+margin or b[1]<y+margin or b[2]>x+w-margin or b[3]>y+h-margin:blockers.append(f"Footprint edge-clearance capability: {ref}")
        for i,(ref,a) in enumerate(boxes):
            for other,b in boxes[i+1:]:
                gap=board["footprint_gap_mm"]
                if not (a[2]+gap<=b[0] or b[2]+gap<=a[0] or a[3]+gap<=b[1] or b[3]+gap<=a[1]):blockers.append(f"Footprint overlap: {ref}/{other}")
    except (ValueError,KeyError,TypeError):blockers.append("Malformed board geometry")
    routing=plan["routing"]
    if set(routing)!={"trace_width_mm","clearance_mm","edge_clearance_mm","bend_penalty_mm","extra_keepouts_mm"} or any(type(routing.get(k)) not in (int,float) or not math.isfinite(routing[k]) or routing[k]<=0 for k in ("trace_width_mm","clearance_mm","edge_clearance_mm","bend_penalty_mm")):
        blockers.append("Malformed routing settings")
    elif routing["trace_width_mm"]<.2 or routing["clearance_mm"]<max(.2,req["manufacturing"]["minimum_clearance_mm"]) or routing["edge_clearance_mm"]<.5:
        blockers.append("Routing dimensions violate qualified native minimums/requirements")
    if routing.get("extra_keepouts_mm")!=[]:blockers.append("Planning qualification extension required for additional routing keepouts")
    for issue in plan["unresolved"]:
        (blockers if issue["blocks_generation"] else warnings).append(issue["issue"])
    source_hashes=[record["source"] for record in library_records+footprint_records]+sources
    code=[p for folder in ("planning","schematic","pcb","routing","kicad_cli") for p in (Path(__file__).parent.parent/folder).glob('*.py')]
    code.extend(Path("schemas").glob('*.schema.json'))
    binding={"plan":fingerprint(path),"sources":source_hashes,"implementation":[fingerprint(p) for p in sorted(code)]}
    result={"eligible_for_approval":not blockers,"blockers":sorted(set(blockers)),"warnings":sorted(set(warnings)),
            "manufacturing_release_allowed":False,"calculations":calculation,"symbols":library_records,"footprints":footprint_records,
            "binding":binding,"binding_digest":digest(binding),"assumptions_acknowledgment_required":plan["purpose"]=="assumed_demo"}
    audit(LOG,{"type":"validation","operation":"engineering_plan_assessment","passed":not blockers,"plan":str(path),"assessment":result})
    return result


def review(plan_path,output_dir):
    output=Path(output_dir)
    if output.exists():raise ValueError("Review directory must be new")
    assessment=assess(plan_path)
    plan=load_spec(plan_path)
    output.mkdir(parents=True)
    (output/"assessment.json").write_text(json.dumps(assessment,indent=2)+"\n",encoding="utf-8")
    lines=["# Engineering design review: "+plan["plan_id"],"",plan["prompt"],"",
           "Interpretation: Codex authored the architecture and structured plan; Python did not parse this prompt.","",
           "Purpose: "+plan["purpose"],"",plan["architecture"]["description"],"","## Requirements and decisions",""]
    for decision in plan["architecture"]["decisions"]:lines.append("- "+decision)
    lines.extend(["","## Chosen symbolic components", "", "| Ref | Value | Symbol | Footprint | MPN / datasheet |", "|---|---|---|---|---|"])
    for c in plan["circuit"]["components"]:
        detail=next(item for item in plan["components"] if item["reference"]==c["reference"])
        lines.append(f"| {c['reference']} | {c['value']} | {c['symbol']} | {plan['pcb']['footprints'][c['reference']]['library_id']} | {detail['mpn']['value'] or 'Unknown; no product rating verified'} / {detail['datasheet_id'] or 'missing'} |")
    lines.extend(["","## Calculations (conditional on declared assumptions)",""])
    for key,value in assessment["calculations"].items():lines.append(f"- {key}: {value}")
    lines.extend(["","## Claim evidence and uncertainty","","```json",json.dumps({"requirements":plan["requirements"],"components":plan["components"],"evidence":plan["evidence"]},indent=2),"```", "",
                  "## Installed-library evidence","","```json",json.dumps({"symbols":assessment["symbols"],"footprints":assessment["footprints"]},indent=2),"```", "",
                  "## Unresolved requirements and capability limits",""])
    lines.extend("- BLOCKER: "+item for item in assessment["blockers"])
    lines.extend("- UNCERTAINTY: "+item for item in assessment["warnings"])
    if not assessment["blockers"]:lines.append("- No generation capability blockers detected for this plan. Placement/routing feasibility still requires native validation after approval.")
    lines.extend(["","## Human approval gate","", "No native artifact generation is authorized by this report. Approval must explicitly identify this plan/review and acknowledge its assumptions. Unsupported plans cannot be approved.",
                  "", "Binding digest: `"+assessment["binding_digest"]+"`", "", "Approval covers a design experiment only. Manufacturing release, ordering and uploads remain forbidden. No prices or availability were asserted.",
                  "", "Every generated schematic/PCB revision requires its own manual GUI inspection; CLI checks do not establish GUI compatibility."])
    (output/"design-review.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    return assessment


def approve(plan_path,review_dir,output,statement,acknowledge=False,*,test_only=False):
    previous=json.loads((Path(review_dir)/"assessment.json").read_text())
    current=assess(plan_path)
    if previous["binding_digest"]!=current["binding_digest"]:raise ValueError("Plan, evidence, schemas or implementation changed; regenerate review before approval")
    if not current["eligible_for_approval"]:raise ValueError("Unsupported/unresolved plan cannot be approved: "+"; ".join(current["blockers"]))
    if not statement.strip():raise ValueError("Explicit human approval statement required")
    if current["assumptions_acknowledgment_required"] and not acknowledge:raise ValueError("Explicit assumption acknowledgment is required")
    receipt={"type":"engineering_plan_approval","recorded_utc":datetime.now(timezone.utc).isoformat(),
             "source":"unit_test_only" if test_only else "explicit_user_confirmation", "statement":statement,
             "assumptions_acknowledged":acknowledge,"binding_digest":current["binding_digest"],
             "review_files":[fingerprint(Path(review_dir)/"assessment.json"),fingerprint(Path(review_dir)/"design-review.md")],
             "plan":current["binding"]["plan"],"scope":"native engineering experiment only; no release/order/upload"}
    with Path(output).open("x",encoding="utf-8") as stream:json.dump(receipt,stream,indent=2);stream.write("\n")
    audit(LOG,{"type":"manual_approval","receipt":receipt})
    return receipt


def require_approval(plan_path,approval_path):
    current=assess(plan_path)
    receipt=json.loads(Path(approval_path).read_text())
    if not current["eligible_for_approval"]:raise ValueError("Generation blocked by capabilities or unresolved requirements")
    if receipt.get("type")!="engineering_plan_approval" or receipt.get("source")!="explicit_user_confirmation" or not receipt.get("statement","").strip():
        raise ValueError("Valid explicit human approval receipt required; test receipts cannot authorize generation")
    if receipt.get("binding_digest")!=current["binding_digest"]:raise ValueError("Approval is stale: plan/evidence/code/schema/library binding changed")
    if not receipt.get("review_files") or any(fingerprint(Path(saved["path"]))!=saved for saved in receipt["review_files"]):
        raise ValueError("Approved review files are missing or changed")
    if current["assumptions_acknowledgment_required"] and receipt.get("assumptions_acknowledged") is not True:raise ValueError("Assumptions were not approved")
    return current


def generate(plan_path,approval_path,output_dir):
    assessment=require_approval(plan_path,approval_path)  # Must run before creating files/directories.
    plan=load_spec(plan_path);output=Path(output_dir).resolve()
    if output.exists():raise ValueError("Generation directory must be new")
    output.mkdir(parents=True)
    circuit=deepcopy(plan["circuit"])
    spec=output/"circuit.json"
    spec.write_text(json.dumps(circuit,indent=2)+"\n",encoding="utf-8")
    schematic=output/(circuit["name"]+".kicad_sch")
    manifest=generate_schematic(spec,schematic,log=LOG)
    tool=KiCad(log=LOG)
    erc=tool.erc(schematic,output/"erc.json")
    tool.netlist(schematic,output/"netlist.xml")
    from tools.schematic.generator import assert_connectivity
    connectivity=assert_connectivity(circuit,output/"netlist.xml",log=LOG)
    pcb_spec=deepcopy(circuit)
    pcb_spec["pcb"]={"schematic_source":str(schematic),"phase2a_netlist":str(output/"netlist.xml"),**plan["pcb"]}
    pcb_file=output/"circuit_pcb.json";pcb_file.write_text(json.dumps(pcb_spec,indent=2)+"\n",encoding="utf-8")
    from tools.pcb.generator import generate as generate_pcb
    board=generate_pcb(pcb_file,output/"pcb_unrouted",log=LOG)
    route_file=output/"routing.json";route_file.write_text(json.dumps(plan["routing"],indent=2)+"\n",encoding="utf-8")
    from tools.routing.pipeline import route_board
    routed=route_board(board["native_board"]["path"],output/"pcb_routed",route_file,log=LOG)
    report={"passed":True,"approval":fingerprint(Path(approval_path).resolve()),"binding_digest":assessment["binding_digest"],
            "schematic":manifest["schematic"],"erc":erc,"connectivity":connectivity,"unrouted_drc":board["drc"],
            "routed_board":routed["output_board"],"routed_drc_exit":routed["drc_exit"],"physical_connectivity":routed["physical_connectivity"],
            "manufacturing_release_allowed":False,"gui_compatibility":"pending_manual_inspection_of_each_new_revision"}
    (output/"generation-report.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    audit(LOG,{"type":"validation","operation":"approved_plan_generation","passed":True,"report":report})
    return report
