"""Visible wire presentation for the qualified R/LED/two-pin-connector topology.

Preserves root/symbol/pin UUIDs and electrical identity. Not an arbitrary schematic
autorouter; explicit native ERC/netlist verification is required after layout.
"""
import argparse
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from .sexpr import parse,children,child,dumps,n,Atom


def wire_series_led(source,output):
    source,output=Path(source).resolve(),Path(output).resolve()
    if output.exists():raise ValueError("Wired schematic revision must be new")
    tree=parse(source.read_text(encoding="utf-8-sig"))
    instances=children(tree,"symbol")
    by_id={child(s,"lib_id")[1]:s for s in instances}
    required={"Connector_Generic:Conn_01x02","Device:R","Device:LED"}
    if len(instances)!=3 or set(by_id)!=required:raise ValueError("Visible series layout supports exactly the qualified connector, R and LED")
    # Read actual net names from the existing labels at the outward wire stubs.
    labels={tuple(float(v) for v in child(label,"at")[1:3]):label[1] for label in children(tree,"label")}
    library={s[1]:s for s in children(child(tree,"lib_symbols"),"symbol")}
    pin_nets={};local_pins={}
    for lib_id,instance in by_id.items():
        x,y,angle=map(float,child(instance,"at")[1:])
        if angle!=0:raise ValueError("Series layout requires unrotated original instances")
        pins={}
        for unit in children(library[lib_id],"symbol"):
            for pin in children(unit,"pin"):
                import math
                at=child(pin,"at");px,py,pa=map(float,at[1:])
                number=child(pin,"number")[1];pins[number]=(px,py)
                end=(round(x+px-5.08*math.cos(math.radians(pa)),6),round(y-py+5.08*math.sin(math.radians(pa)),6))
                if end not in labels:raise ValueError("Cannot establish original pin-to-label net identity")
                pin_nets[(lib_id,number)]=labels[end]
        local_pins[lib_id]=pins
    j,r,d="Connector_Generic:Conn_01x02","Device:R","Device:LED"
    if not(pin_nets[(j,"1")]==pin_nets[(r,"1")] and pin_nets[(j,"2")]==pin_nets[(d,"1")] and pin_nets[(r,"2")]==pin_nets[(d,"2")] and len(set(pin_nets.values()))==3):
        raise ValueError("Existing topology is not the qualified series LED circuit")
    positions={j:(60.96,55.88),r:(91.44,45.72),d:(91.44,71.12)}
    for lib_id,instance in by_id.items():
        at=child(instance,"at");oldx,oldy=map(float,at[1:3]);x,y=positions[lib_id]
        at[1:3]=[x,y]
        for prop in children(instance,"property"):
            location=child(prop,"at");location[1]=round(float(location[1])+x-oldx,6);location[2]=round(float(location[2])+y-oldy,6)
    def endpoint(lib_id,pin):
        x,y=positions[lib_id];px,py=local_pins[lib_id][pin]
        return (round(x+px,6),round(y-py,6))
    paths=[(pin_nets[(j,"1")],[endpoint(j,"1"),(45.72,55.88),(45.72,30.48),(91.44,30.48),endpoint(r,"1")]),
           (pin_nets[(j,"2")],[endpoint(j,"2"),(40.64,58.42),(40.64,91.44),(87.63,91.44),endpoint(d,"1")]),
           (pin_nets[(r,"2")],[endpoint(r,"2"),(91.44,55.88),(111.76,55.88),(111.76,71.12),endpoint(d,"2")])]
    tree[:]=[item for item in tree if not (isinstance(item,list) and item and item[0] in ("wire","label","junction"))]
    for name,points in paths:
        for a,b in zip(points,points[1:]):
            if a==b:continue
            tree.append(n("wire",n("pts",n("xy",*a),n("xy",*b)),n("stroke",n("width",0),n("type",Atom("default"))),n("uuid",str(uuid4()))))
        x,y=points[2]
        tree.append(n("label",name,n("at",x,y,0),n("effects",n("font",n("size",1.0,1.0)),n("justify",Atom("left"),Atom("bottom"))),n("uuid",str(uuid4()))))
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.open("x",encoding="utf-8",newline="\n") as stream:stream.write(dumps(tree)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("source");parser.add_argument("--output",required=True)
    args=parser.parse_args();wire_series_led(args.source,args.output)
