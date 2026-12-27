"""Independent physical copper graph from saved native S-expressions.

Does not import routing-engine obstacle/pathfinding code or trust segment net
names as connectivity proof. Supports orthogonal capsules and axis-aligned,
circular-drilled rectangular/circular pads. Pad contacts exclude the drill void.
"""
import math
from pathlib import Path
from tools.schematic.sexpr import parse,child,children
from tools.pcb.verify import xml_endpoints


def point_segment(point,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    scale=dx*dx+dy*dy
    t=max(0,min(1,((point[0]-a[0])*dx+(point[1]-a[1])*dy)/scale)) if scale else 0
    return math.hypot(point[0]-a[0]-t*dx,point[1]-a[1]-t*dy)


def segment_distance(a,b,c,d):
    def cross(u,v):return u[0]*v[1]-u[1]*v[0]
    u=(b[0]-a[0],b[1]-a[1]);v=(d[0]-c[0],d[1]-c[1]);w=(c[0]-a[0],c[1]-a[1])
    det=cross(u,v)
    if abs(det)>1e-12 and 0<=cross(w,v)/det<=1 and 0<=cross(w,u)/det<=1:
        return 0
    return min(point_segment(a,c,d),point_segment(b,c,d),point_segment(c,a,b),point_segment(d,a,b))


def rect_distance(a,b,box):
    def point_rect(p):
        return math.hypot(max(box[0]-p[0],0,p[0]-box[2]),max(box[1]-p[1],0,p[1]-box[3]))
    corners=[(box[0],box[1]),(box[2],box[1]),(box[2],box[3]),(box[0],box[3])]
    return min(point_rect(a),point_rect(b),*[segment_distance(a,b,c,d) for c,d in zip(corners,corners[1:]+corners[:1])])


def gap(a,b):
    if a["kind"]!="track" and b["kind"]=="track":
        return gap(b,a)
    if a["kind"]=="track":
        if b["kind"]=="track":
            return segment_distance(a["a"],a["b"],b["a"],b["b"])-a["radius"]-b["radius"]
        distance=(point_segment(b["center"],a["a"],a["b"])-b["radius"] if b["kind"]=="circle" else rect_distance(a["a"],a["b"],b["box"]))
        return distance-a["radius"]
    if a["kind"]==b["kind"]=="circle":
        return math.dist(a["center"],b["center"])-a["radius"]-b["radius"]
    if a["kind"]=="rect" and b["kind"]=="circle":
        return gap(b,a)
    if a["kind"]=="circle":
        return rect_distance(a["center"],a["center"],b["box"])-a["radius"]
    aa,bb=a["box"],b["box"]
    return math.hypot(max(aa[0]-bb[2],bb[0]-aa[2],0),max(aa[1]-bb[3],bb[1]-aa[3],0))


def contact(a,b):
    if gap(a,b)>1e-7:
        return False
    if a["kind"]!="track" and b["kind"]=="track":
        a,b=b,a
    if a["kind"]=="track" and b["kind"]!="track" and b["hole"]:
        # Copper entirely inside a circular drill void does not contact its annulus.
        return max(math.dist(a["a"],b["center"]),math.dist(a["b"],b["center"]))+a["radius"]>b["hole"]+1e-7
    return True


def shapes(path):
    tree=parse(Path(path).read_text(encoding="utf-8-sig"))
    if children(tree,"via") or children(tree,"zone") or children(tree,"arc"):
        raise ValueError("Unsupported via/zone/arc in independent copper verification")
    copper=[];endpoints={}
    for fp in children(tree,"footprint"):
        if child(fp,"layer")[1]!="F.Cu":
            raise ValueError("Independent checker supports front-side footprints only")
        ref=next(p[2] for p in children(fp,"property") if p[1]=="Reference")
        at=[float(v) for v in child(fp,"at")[1:]]
        if len(at)>2 and at[2]%360:
            raise ValueError("Independent checker currently requires unrotated footprints")
        for pad in children(fp,"pad"):
            if not {"F.Cu","*.Cu"}.intersection(child(pad,"layers")[1:]):
                raise ValueError("Pad has no physical front-layer copper")
            if pad[3] not in ("circle","rect"):
                raise ValueError("Unsupported pad shape")
            local=[float(v) for v in child(pad,"at")[1:]]
            if len(local)>2 and local[2]%360:
                raise ValueError("Independent checker requires unrotated pads")
            center=[at[0]+local[0],at[1]+local[1]]
            sx,sy=map(float,child(pad,"size")[1:])
            if pad[3]=="circle" and abs(sx-sy)>1e-7:
                raise ValueError("Noncircular ellipse unsupported")
            net=child(pad,"net")[-1]
            key=ref+"."+pad[1]
            if key in endpoints:
                raise ValueError("Duplicate pad identity")
            endpoints[key]=net
            drill=children(pad,"drill")
            if drill and (len(drill[0])!=2 or not str(drill[0][1]).replace('.','',1).isdigit()):
                raise ValueError("Unsupported drill shape/offset")
            copper.append({"key":key,"net":net,"kind":str(pad[3]),"center":center,"radius":sx/2,
                           "box":[center[0]-sx/2,center[1]-sy/2,center[0]+sx/2,center[1]+sy/2],
                           "hole":float(drill[0][1])/2 if drill else 0})
    for index,seg in enumerate(children(tree,"segment")):
        if child(seg,"layer")[1]!="F.Cu":
            raise ValueError("Unsupported second-layer segment")
        a,b=[float(v) for v in child(seg,"start")[1:]],[float(v) for v in child(seg,"end")[1:]]
        if (a[0]!=b[0] and a[1]!=b[1]) or math.dist(a,b)<1e-7:
            raise ValueError("Unsupported nonorthogonal or zero-length copper")
        copper.append({"key":"track/"+str(index),"kind":"track","a":a,"b":b,"net":child(seg,"net")[-1],"radius":float(child(seg,"width")[1])/2})
    return tree,copper,endpoints


def verify(board,schematic_netlist,source_board,config):
    tree,copper,endpoints=shapes(board)
    source=parse(Path(source_board).read_text(encoding="utf-8-sig"))
    if children(tree,"footprint")!=children(source,"footprint"):
        raise ValueError("Footprints, UUID paths, values or pads changed")
    if children(tree,"layers")!=children(source,"layers") or children(tree,"gr_line")!=children(source,"gr_line"):
        raise ValueError("Layers or outline changed")
    components,expected=xml_endpoints(schematic_netlist)
    byref={next(p[2] for p in children(fp,"property") if p[1]=="Reference"):fp for fp in children(tree,"footprint")}
    if set(byref)!=set(components):
        raise ValueError("Schematic/PCB reference identities differ")
    for ref,fp in byref.items():
        props={p[1]:p[2] for p in children(fp,"property")}
        if child(fp,"path")[1]!=components[ref]["path"] or props["Value"]!=components[ref]["value"] or fp[1]!=components[ref]["footprint"]:
            raise ValueError("Schematic symbol UUID path, value or footprint association differs")
    if endpoints!={ref+"."+pin:net for (ref,pin),net in expected.items()}:
        raise ValueError("Pad-net endpoint sets differ from actual schematic export")
    edges=[e for e in children(tree,"gr_line") if child(e,"layer")[1]=="Edge.Cuts"]
    pts=[[float(v) for v in child(e,k)[1:]] for e in edges for k in ("start","end")]
    bounds=[min(v[0] for v in pts),min(v[1] for v in pts),max(v[0] for v in pts),max(v[1] for v in pts)]
    parent=list(range(len(copper)))
    pads=[item for item in copper if item["kind"]!="track"]
    for track in (item for item in copper if item["kind"]=="track"):
        if any(pad["hole"] and max(math.dist(track["a"],pad["center"]),math.dist(track["b"],pad["center"]))+track["radius"]<=pad["hole"]+1e-7 for pad in pads):
            # A nominal segment entirely drilled away must not gain a graph edge
            # by intersecting another trace's nominal centerline inside the void.
            raise ValueError("Disconnected physical copper: segment entirely inside drill void")
    def find(i):
        while i!=parent[i]:
            parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(copper):
        if a["kind"]=="track":
            r=a["radius"]+config["edge_clearance_mm"]
            if any(not bounds[0]+r-1e-7<=point[0]<=bounds[2]-r+1e-7 or not bounds[1]+r-1e-7<=point[1]<=bounds[3]-r+1e-7 for point in (a["a"],a["b"])):
                raise ValueError("Copper violates board-edge clearance")
        for j in range(i):
            b=copper[j]
            touch=contact(a,b)
            if a["net"]!=b["net"]:
                if touch:
                    raise ValueError(f"Incorrect-net physical short: {a['key']} {b['key']}")
                if gap(a,b)+1e-7<config["clearance_mm"]:
                    raise ValueError(f"Insufficient physical copper clearance: {a['key']} {b['key']}")
            elif touch:
                parent[find(i)]=find(j)
    result={}
    for net in sorted(set(endpoints.values())):
        members=[i for i,item in enumerate(copper) if item["net"]==net]
        if len({find(i) for i in members})!=1:
            raise ValueError(f"Disconnected physical copper graph: {net}")
        result[net]=sorted(item["key"] for item in copper if item["net"]==net and item["kind"]!="track")
    if any(item["net"] not in result for item in copper):
        raise ValueError("Unexpected net on copper")
    return {"passed":True,"physical_net_components":result,"track_count":len(children(tree,"segment")),
            "pad_count":len(endpoints),"shorts":0,"disconnected_nets":0,"footprints_unchanged":True,"schematic_uuid_paths_verified":True,
            "method":"Independent saved-file copper-contact graph, drill-void checks and cross-net clearance tests"}
