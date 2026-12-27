"""Independent saved-file checks: no pcbnew and no worker plan construction code."""
from collections import Counter
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import UUID

from tools.schematic.sexpr import parse,child,children


def xml_endpoints(path):
    root=ET.parse(path).getroot()
    endpoints={}
    components={}
    for c in root.findall("components/comp"):
        ref=c.attrib["ref"]
        if ref in components:
            raise ValueError("Duplicate schematic component")
        sheet=c.find("sheetpath").attrib["tstamps"]
        stamps=c.findtext("tstamps").split()
        if len(stamps)!=1:
            raise ValueError("Ambiguous symbol instance")
        components[ref]={"value":c.findtext("value"),"path":sheet.rstrip("/")+"/"+stamps[0],
                         "footprint":c.findtext("footprint", "")}
    for net in root.findall("nets/net"):
        for pin in net.findall("node"):
            key=(pin.attrib["ref"],pin.attrib["pin"])
            if key in endpoints:
                raise ValueError("Duplicate netlist pin")
            endpoints[key]=net.attrib["name"]
    return components,endpoints


def verify_board(board_path,netlist_path,plan,phase2a_netlist):
    tree=parse(Path(board_path).read_text(encoding="utf-8-sig"))
    if tree[0]!="kicad_pcb":
        raise ValueError("Not a native PCB")
    if any(children(tree,tag) for tag in ("segment","via","arc","zone")):
        raise ValueError("Unexpected copper routing or zones")
    copper=[layer[1] for layer in child(tree,"layers")[1:] if isinstance(layer,list) and str(layer[1]).endswith(".Cu")]
    if set(copper)!={"F.Cu","B.Cu"} or len(copper)!=2:
        raise ValueError("Board must have exactly two copper layers")
    sch,expected=xml_endpoints(netlist_path)
    old,old_endpoints=xml_endpoints(phase2a_netlist)
    if expected!=old_endpoints or {r:(c["value"],c["path"]) for r,c in sch.items()}!={r:(c["value"],c["path"]) for r,c in old.items()}:
        raise ValueError("Board source differs from Phase 2A identity/netlist")
    netcodes={str(net[1]):net[2] for net in children(tree,"net")}
    actual,identities={},{}
    byref={c["reference"]:c for c in plan["components"]}
    for fp in children(tree,"footprint"):
        props={p[1]:p[2] for p in children(fp,"property")}
        ref=props.get("Reference")
        if ref not in sch or ref in identities:
            raise ValueError("Unexpected/duplicate PCB reference")
        if props.get("Value")!=sch[ref]["value"] or fp[1]!=sch[ref]["footprint"]:
            raise ValueError(f"Footprint/value mismatch: {ref}")
        if child(fp,"path")[1]!=sch[ref]["path"]:
            raise ValueError(f"Schematic UUID association mismatch: {ref}")
        identities[ref]={"path":child(fp,"path")[1],"footprint":fp[1],"value":props["Value"]}
        position=child(fp,"at")[1:]
        coordinates=[float(v) for v in position]
        if len(coordinates)==2:
            coordinates.append(0)
        wanted=byref[ref]["placement"]
        if any(abs(a-b)>1e-6 for a,b in zip(coordinates,wanted)):
            raise ValueError(f"Saved placement mismatch: {ref}")
        numbers=[]
        for pad in children(fp,"pad"):
            number=pad[1]
            numbers.append(number)
            net=child(pad,"net")
            # KiCad 10.0.8 saves name-only pad nets; older boards use code/name.
            name=net[2] if len(net)>2 else netcodes.get(str(net[1]),net[1])
            actual[(ref,number)]=name
        if len(numbers)!=len(set(numbers)) or set(numbers)!=set(byref[ref]["pad_nets"]):
            raise ValueError(f"Saved pad numbering mismatch: {ref}")
    if set(identities)!=set(sch) or actual!=expected:
        raise ValueError("PCB pad endpoint sets differ from exported schematic netlist")
    x,y=plan["board"]["origin_mm"]
    w,h=plan["board"]["size_mm"]
    wanted_corners={(x,y),(x+w,y),(x+w,y+h),(x,y+h)}
    edges=[line for line in children(tree,"gr_line") if child(line,"layer")[1]=="Edge.Cuts"]
    degree=Counter()
    pairs=set()
    for edge in edges:
        start=tuple(float(v) for v in child(edge,"start")[1:])
        end=tuple(float(v) for v in child(edge,"end")[1:])
        if start==end or start not in wanted_corners or end not in wanted_corners or not (start[0]==end[0] or start[1]==end[1]):
            raise ValueError("Invalid board outline segment")
        degree.update([start,end])
        pairs.add(frozenset((start,end)))
    if len(edges)!=4 or len(pairs)!=4 or set(degree)!=wanted_corners or any(v!=2 for v in degree.values()):
        raise ValueError("Board outline is not a closed rectangle")
    ids=[]
    def walk(item):
        if item and item[0]=="uuid":
            UUID(item[1])
            ids.append(item[1])
        for sub in item:
            if isinstance(sub,list):
                walk(sub)
    walk(tree)
    if len(ids)!=len(set(ids)):
        raise ValueError("Duplicate native PCB UUIDs")
    return {"passed":True,"component_count":len(identities),"pad_count":len(actual),
            "identities":identities,"net_endpoints":{net:sorted([list(k) for k,v in actual.items() if v==net]) for net in sorted(set(actual.values()))},
            "outline_closed":True,"outline_segment_count":4,"copper_layers":copper,
            "unique_uuid_count":len(ids),"unrouted":True,"phase2a_netlist_matches":True}
