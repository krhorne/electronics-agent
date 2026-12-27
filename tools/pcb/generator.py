"""Python 3.14 orchestration; native serialization delegated to bundled pcbnew."""
from copy import deepcopy
import json
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from tools.kicad_cli import KiCad, OperationError, host
from tools.kicad_cli.runner import audit, command, fingerprint
from tools.schematic.generator import load_spec, validate_spec
from tools.schematic.library import Library
from tools.schematic.sexpr import child, children, dumps, n, parse


def netlist_data(path):
    root = ET.parse(path).getroot()
    if root.tag != "export":
        raise ValueError("Not a KiCad XML netlist")
    components, endpoints = {}, {}
    for c in root.findall("components/comp"):
        ref = c.attrib["ref"]
        if ref in components:
            raise ValueError("Duplicate netlist reference")
        props = {p.attrib["name"]:p.get("value", "") for p in c.findall("property")}
        lib=c.find("libsource")
        sheet=c.find("sheetpath")
        stamps=c.findtext("tstamps", "").split()
        if sheet is None or sheet.get("tstamps") != "/" or len(stamps)!=1:
            raise ValueError("Stage 1 requires a single root-sheet symbol instance")
        components[ref] = {"value":c.findtext("value"), "symbol":lib.get("lib")+":"+lib.get("part"),
                           "path":sheet.get("tstamps").rstrip("/")+"/"+stamps[0],
                           "fields":props, "footprint":c.findtext("footprint", "")}
    types,names={},{}
    for net in root.findall("nets/net"):
        for node in net.findall("node"):
            key=(node.get("ref"),node.get("pin"))
            if key in endpoints:
                raise ValueError("Duplicate exported pin")
            endpoints[key]=net.get("name")
            types[key]=node.get("pintype")
            names[key]=node.get("pinfunction", "")
    return components,endpoints,types,names


def prepare(spec_path, tool):
    spec_path=Path(spec_path).resolve()
    spec=load_spec(spec_path)
    base=deepcopy(spec)
    settings=base.pop("pcb",None)
    library=Library(host.share(tool.executable)/"symbols")
    validate_spec(base,library)
    required={"schematic_source","phase2a_netlist","origin_mm","size_mm","thickness_mm",
              "edge_clearance_mm","footprint_gap_mm","copper_layers","footprints"}
    if not isinstance(settings,dict) or set(settings)!=required:
        raise ValueError("Invalid PCB specification fields")
    if type(settings["copper_layers"]) is not int or settings["copper_layers"]!=2:
        raise ValueError("Only two copper layers are supported")
    for key in ("origin_mm","size_mm"):
        values=settings[key]
        if not isinstance(values,list) or len(values)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
            raise ValueError(f"Invalid board dimensions/origin: {key}")
    if any(not 10<=v<=300 for v in settings["size_mm"]):
        raise ValueError("Board dimensions must be 10..300 mm")
    for key in ("thickness_mm","edge_clearance_mm","footprint_gap_mm"):
        value=settings[key]
        if type(value) not in (float,int) or not math.isfinite(value) or value<=0:
            raise ValueError(f"Invalid positive board constraint: {key}")
    source=(spec_path.parent/settings["schematic_source"]).resolve()
    baseline=(spec_path.parent/settings["phase2a_netlist"]).resolve()
    if not source.is_file() or source.suffix!=".kicad_sch" or not baseline.is_file():
        raise ValueError("Missing source schematic/Phase 2A exported netlist")
    mappings=settings["footprints"]
    refs={c["reference"] for c in base["components"]}
    if not isinstance(mappings,dict) or set(mappings)!=refs:
        raise ValueError("Footprint mappings must cover exactly the schematic references")
    fp_root=host.share(tool.executable)/"footprints"
    provenance=[]
    for comp in base["components"]:
        ref=comp["reference"]
        mapping=mappings[ref]
        if not isinstance(mapping,dict) or set(mapping)!={"library_id","pad_to_pin","pad_nets","placement_mm"}:
            raise ValueError(f"Malformed footprint mapping: {ref}")
        fid=mapping["library_id"]
        if not isinstance(fid,str) or not re.fullmatch(r"[A-Za-z0-9_.+-]+:[A-Za-z0-9_.+-]+",fid):
            raise ValueError(f"Invalid footprint library ID: {ref}")
        lib,name=fid.split(":")
        file=fp_root/(lib+".pretty")/(name+".kicad_mod")
        if not file.is_file():
            raise ValueError(f"Installed footprint not found: {fid}")
        footprint=parse(file.read_text(encoding="utf-8-sig"))
        pads=[pad[1] for pad in children(footprint,"pad")]
        if len(pads)!=len(set(pads)) or set(pads)!=set(comp["pins"]):
            raise ValueError(f"Footprint-pad-to-symbol-pin numbering mismatch: {ref}")
        identity={pin:pin for pin in comp["pins"]}
        if mapping["pad_to_pin"]!=identity:
            raise ValueError(f"Native synchronization requires pad number = symbol pin number: {ref}")
        if mapping["pad_nets"]!=comp["pins"]:
            raise ValueError(f"Explicit pad-net assignments disagree with symbol pins: {ref}")
        if not any(children(item,"layer") and child(item,"layer")[1]=="F.CrtYd" for item in footprint if isinstance(item,list)):
            raise ValueError(f"Footprint lacks a front courtyard: {ref}")
        placement=mapping["placement_mm"]
        if not isinstance(placement,list) or len(placement)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in placement) or placement[2] not in (0,90,180,270):
            raise ValueError(f"Invalid deterministic placement: {ref}")
        provenance.append(fingerprint(file))
    return base,settings,source,baseline,fp_root,provenance


def worker(action,plan,board,result,tool):
    interpreter=host.python(tool.executable)
    response=command([interpreter,Path(__file__).with_name("worker.py"),action,plan,board,"--result",result],tool.log)
    if response.returncode:
        raise OperationError(response.stderr.strip(),response.returncode)
    return json.loads(Path(result).read_text(encoding="utf-8"))


def generate(spec_path,output_dir,log="logs/phase2b.jsonl"):
    event={"type":"validation","operation":"pcb_stage1_generate","passed":False}
    tool=KiCad(log=log)
    try:
        host.require(tool,"Stage 1")
        base,settings,source,baseline,fp_root,provenance=prepare(spec_path,tool)
        original=fingerprint(source)
        output=Path(output_dir).resolve()
        if output.exists():
            raise ValueError("Output directory must be new; original files are never overwritten")
        output.mkdir(parents=True)
        tree=parse(source.read_text(encoding="utf-8-sig"))
        for instance in children(tree,"symbol"):
            ref=next(p[2] for p in children(instance,"property") if p[1]=="Reference")
            props={p[1]:p for p in children(instance,"property")}
            props["Footprint"][2]=settings["footprints"][ref]["library_id"]
            for project in children(child(instance,"instances"),"project"):
                project[1]=base["name"]
        staged=output/(base["name"]+".kicad_sch")
        staged.write_text(dumps(tree)+"\n",encoding="utf-8",newline="\n")
        tool.erc(staged,output/"erc.json")
        tool.netlist(source,output/"source-netlist.xml")
        tool.netlist(staged,output/"netlist.xml")
        exported,endpoints,types,names=netlist_data(output/"netlist.xml")
        for reference in (baseline,output/"source-netlist.xml"):
            old,old_endpoints,_,_=netlist_data(reference)
            if old_endpoints!=endpoints or {r:(c["value"],c["symbol"],c["path"]) for r,c in old.items()}!={r:(c["value"],c["symbol"],c["path"]) for r,c in exported.items()}:
                raise ValueError("Source/staged/Phase 2A netlist identities or endpoints differ")
        expected={(c["reference"],pin):"/"+net for c in base["components"] for pin,net in c["pins"].items()}
        if endpoints!=expected:
            raise ValueError("Exported netlist differs from structured specification")
        if {c["reference"]:(c["value"],c["symbol"]) for c in base["components"]}!={ref:(c["value"],c["symbol"]) for ref,c in exported.items()}:
            raise ValueError("Schematic references/values/libraries differ from specification")
        plan={"name":base["name"],"board":{k:settings[k] for k in ("origin_mm","size_mm","thickness_mm","edge_clearance_mm","footprint_gap_mm")},
              "footprint_root":str(fp_root),"components":[]}
        for c in base["components"]:
            ref=c["reference"]
            mapping=settings["footprints"][ref]
            exported_comp=exported[ref]
            if exported_comp["footprint"]!=mapping["library_id"]:
                raise ValueError("Footprint assignment not exported by KiCad")
            plan["components"].append({"reference":ref,"value":c["value"],"footprint":mapping["library_id"],
                "path":exported_comp["path"],"sheetfile":exported_comp["fields"]["Sheetfile"],
                "sheetname":"/","filters":exported_comp["fields"].get("ki_fp_filters", ""),
                "placement":mapping["placement_mm"],"pad_nets":{pin:endpoints[(ref,pin)] for pin in c["pins"]},
                "pin_types":{pin:types[(ref,pin)] for pin in c["pins"]},"pin_names":{pin:names[(ref,pin)] for pin in c["pins"]}})
        plan_file=output/"plan.json"
        plan_file.write_text(json.dumps(plan,indent=2),encoding="utf-8")
        # Local table points to the exact installed footprints, without changing global configuration.
        table=n("fp_lib_table",n("version",7))
        for lib in sorted({m["library_id"].split(":")[0] for m in settings["footprints"].values()}):
            table.append(n("lib",n("name",lib),n("type","KiCad"),n("uri",str(fp_root/(lib+".pretty")).replace('\\','/')),n("options",""),n("descr","")))
        (output/"fp-lib-table").write_text(dumps(table)+"\n",encoding="utf-8")
        pcb=output/(base["name"]+".kicad_pcb")
        native=worker("create",plan_file,pcb,output/"native-verification.json",tool)
        # Do not use success of references/nets or DRC parity as proof of UUID association.
        # Native worker separately calls BOARD.FindFootprintByPath for exported component paths.
        from .verify import verify_board
        independent=verify_board(pcb,output/"netlist.xml",plan,baseline)
        (output/"independent-verification.json").write_text(json.dumps(independent,indent=2),encoding="utf-8")
        drc=command([tool.executable,"pcb","drc","--schematic-parity","--severity-all","--exit-code-violations","--format","json","--output",output/"drc.json",pcb],tool.log)
        report=json.loads((output/"drc.json").read_text(encoding="utf-8-sig"))
        findings=report["violations"]+report["unconnected_items"]+report["schematic_parity"]
        expected_unconnected=[v for v in report["unconnected_items"] if v["type"]=="unconnected_items"]
        other=[v for v in findings if v not in expected_unconnected]
        airwires=sum(max(0,list(endpoints.values()).count(net)-1) for net in set(endpoints.values()))
        if len(expected_unconnected)!=airwires:
            raise ValueError(f"Unexpected unrouted connection count: expected {airwires}, got {len(expected_unconnected)}")
        classification={"drc_exit_code":drc.returncode,"drc_passed":drc.returncode==0,
             "expected_unconnected_count":len(expected_unconnected),"predicted_unconnected_count":airwires,"other_findings":other,
             "ignored_checks":report.get("ignored_checks",[]),"included_severities":report.get("included_severities",[]),
             "severity_counts":{s:sum(v["severity"]==s for v in findings) for s in ("error","warning","exclusion")}}
        (output/"drc-classification.json").write_text(json.dumps(classification,indent=2),encoding="utf-8")
        if drc.returncode not in (0,5):
            raise OperationError("Native DRC execution failed",drc.returncode)
        if fingerprint(source)!=original:
            raise ValueError("Original schematic changed")
        summary={"stage1_checks_passed":not other,"manufacturing_ready":False,"routed":False,
                 "native_board":fingerprint(pcb),"source_schematic":original,"specification":fingerprint(Path(spec_path).resolve()),
                 "footprint_sources":provenance,"native":native,"independent":independent,"drc":classification,
                 "gui_compatibility":"pending_manual_open_confirmation",
                 "association_scope":"Native UUID-path lookup and exported-path semantics checked; interactive updater not executed"}
        (output/"verification.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
        event.update(passed=not other,summary=summary)
        if other:
            raise OperationError("Unexpected DRC findings retained; see drc-classification.json",5)
        return summary
    except Exception as exc:
        event["error"]=str(exc)
        raise
    finally:
        audit(log,event)
