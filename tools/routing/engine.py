"""Rectilinear visibility-grid pathfinding over measured native-board geometry.

No hardcoded LED coordinates, subprocess mocks, vias or zones. Footprint bodies
are blocked except for checked terminal-to-boundary escape corridors.
"""
import heapq
import math


class RoutingError(ValueError):
    pass


def inflate(box,margin):
    return [box[0]-margin,box[1]-margin,box[2]+margin,box[3]+margin]


def intersects(a,b,box):
    """Inclusive orthogonal centerline / closed rectangle intersection."""
    if abs(a[0]-b[0])<1e-7:
        return box[0]-1e-8<=a[0]<=box[2]+1e-8 and max(min(a[1],b[1]),box[1])<=min(max(a[1],b[1]),box[3])+1e-8
    if abs(a[1]-b[1])<1e-7:
        return box[1]-1e-8<=a[1]<=box[3]+1e-8 and max(min(a[0],b[0]),box[0])<=min(max(a[0],b[0]),box[2])+1e-8
    raise RoutingError("Only orthogonal routing segments are supported")


def length(a,b):
    return abs(a[0]-b[0])+abs(a[1]-b[1])


def settings(config,model):
    allowed={"trace_width_mm","clearance_mm","edge_clearance_mm","bend_penalty_mm","extra_keepouts_mm"}
    if set(config)-allowed:
        raise RoutingError("Unknown routing configuration field")
    cfg={"trace_width_mm":.3,"clearance_mm":.25,"edge_clearance_mm":.5,
         "bend_penalty_mm":.25,"extra_keepouts_mm":[],**config}
    for key in allowed-{"extra_keepouts_mm"}:
        if type(cfg[key]) not in (float,int) or not math.isfinite(cfg[key]) or cfg[key]<=0:
            raise RoutingError(f"Invalid positive routing setting: {key}")
    native=model["native_constraints"]
    for key,native_key in (("trace_width_mm","min_track_width_mm"),("clearance_mm","clearance_mm"),("edge_clearance_mm","edge_clearance_mm")):
        if cfg[key]+1e-8<native[native_key]:
            raise RoutingError(f"{key} below native minimum {native[native_key]} mm")
    if not isinstance(cfg["extra_keepouts_mm"],list):
        raise RoutingError("Keepouts must be a list")
    for box in cfg["extra_keepouts_mm"]:
        if not isinstance(box,list) or len(box)!=4 or any(type(v) not in (float,int) or not math.isfinite(v) for v in box) or box[0]>=box[2] or box[1]>=box[3]:
            raise RoutingError("Invalid keepout rectangle")
    return cfg


def route(model,config):
    cfg=settings(config,model)
    width,clearance=cfg["trace_width_mm"],cfg["clearance_mm"]
    padding=width/2+clearance+.02  # Numerical/rounding guard, beyond minimum clearance.
    border=inflate(model["outline"],-(cfg["edge_clearance_mm"]+width/2+.02))
    pads=model["pads"]
    tracks=[dict(track) for track in model["tracks"]]
    generated=[]
    routes=[]
    bodies={ref:inflate(box,padding) for ref,box in model["footprints"].items()}
    def inside(point):
        return border[0]<=point[0]<=border[2] and border[1]<=point[1]<=border[3]
    def obstacles(net):
        foreign=[inflate(pad["box"],padding) for pad in pads if pad["net"]!=net]
        copper=[]
        for track in tracks:
            if track["net"]==net:
                continue
            a,b=track["start"],track["end"]
            copper.append(inflate([min(a[0],b[0]),min(a[1],b[1]),max(a[0],b[0]),max(a[1],b[1])],padding+track["width"]/2))
        return foreign+copper+[inflate(box,padding) for box in cfg["extra_keepouts_mm"]]
    def clear(a,b,boxes):
        return inside(a) and inside(b) and not any(intersects(a,b,box) for box in boxes)
    def portals(pad,other):
        x,y=pad["center"]
        own=bodies[pad["reference"]]
        boxes=other+[box for ref,box in bodies.items() if ref!=pad["reference"]]
        candidates=[(own[0]-.02,y),(own[2]+.02,y),(x,own[1]-.02),(x,own[3]+.02)]
        return [(tuple(round(v,6) for v in end),length((x,y),end)) for end in candidates if clear((x,y),end,boxes)]
    def connection(start,end,net):
        other=obstacles(net)
        sources,goals=portals(start,other),portals(end,other)
        if not sources or not goals:
            raise RoutingError(f"No legal pad escape corridor for {net}: {start['key']} -> {end['key']}")
        boxes=other+list(bodies.values())
        xs={border[0],border[2]}
        ys={border[1],border[3]}
        for point,_ in sources+goals:
            xs.add(point[0]); ys.add(point[1])
        for box in boxes:
            xs.update((box[0]-.02,box[2]+.02))
            ys.update((box[1]-.02,box[3]+.02))
        xs=sorted({round(x,6) for x in xs if border[0]<=x<=border[2]})
        ys=sorted({round(y,6) for y in ys if border[1]<=y<=border[3]})
        xi,yi={v:i for i,v in enumerate(xs)},{v:i for i,v in enumerate(ys)}
        targets={(xi[p[0]],yi[p[1]]):(p,cost) for p,cost in goals}
        queue=[]; distances={}; parents={}; origins={}; serial=0
        for point,cost in sources:
            key=(xi[point[0]],yi[point[1]],2)
            distances[key]=cost; parents[key]=None; origins[key]=point
            heapq.heappush(queue,(cost,serial,key)); serial+=1
        best=None; best_cost=float("inf"); visited=0
        while queue:
            cost,_,state=heapq.heappop(queue)
            if cost!=distances[state] or cost>=best_cost:
                continue
            visited+=1
            i,j,direction=state
            a=(xs[i],ys[j])
            if (i,j) in targets:
                score=cost+targets[(i,j)][1]
                if score<best_cost:
                    best_cost=score; best=state
            for ni,nj,axis in ((i-1,j,0),(i+1,j,0),(i,j-1,1),(i,j+1,1)):
                if not 0<=ni<len(xs) or not 0<=nj<len(ys):
                    continue
                b=(xs[ni],ys[nj])
                if not clear(a,b,boxes):
                    continue
                key=(ni,nj,axis)
                score=cost+length(a,b)+(cfg["bend_penalty_mm"] if direction not in (axis,2) else 0)
                if score+1e-9<distances.get(key,float("inf")):
                    distances[key]=score; parents[key]=state; origins[key]=origins[state]
                    heapq.heappush(queue,(score,serial,key)); serial+=1
        if best is None:
            raise RoutingError(f"No F.Cu path for {net}: blocked by pad/footprint/copper/keepout/edge constraints; {visited} states examined")
        points=[]; state=best
        while state is not None:
            points.append((xs[state[0]],ys[state[1]])); state=parents[state]
        points=[tuple(start["center"]),*reversed(points),tuple(end["center"])]
        simple=[]
        for point in points:
            if simple and length(simple[-1],point)<1e-7:
                continue
            while len(simple)>1 and ((simple[-2][0]==simple[-1][0]==point[0]) or (simple[-2][1]==simple[-1][1]==point[1])):
                simple.pop()
            simple.append(point)
        segments=[{"start":list(a),"end":list(b),"net":net,"width":width,"layer":"F.Cu"} for a,b in zip(simple,simple[1:])]
        tracks.extend(segments); generated.extend(segments)
        routes.append({"net":net,"from":start["key"],"to":end["key"],"points":simple,"states_examined":visited})
    nets=sorted({pad["net"] for pad in pads})
    for net in nets:
        if not net:
            raise RoutingError("Unassigned pad net")
        members=sorted([pad for pad in pads if pad["net"]==net],key=lambda pad:pad["key"])
        connected=[members[0]]; remaining=members[1:]
        while remaining:
            _,_,_,start,end=min((length(a["center"],b["center"]),a["key"],b["key"],a,b) for a in connected for b in remaining)
            connection(start,end,net)
            connected.append(end); remaining.remove(end)
    return {"segments":generated,"routes":routes,"effective_config":cfg,"vias":0,"layers_used":["F.Cu"]}
