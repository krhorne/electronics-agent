"""Generic orthogonal single-sheet wire layout, independent of device topology.

Supply nets use explicit labelled stubs (standard distributed rails); signal nets
use a rectilinear tree. Foreign wires may cross only at straight interior points,
with no junction or segment endpoint at the crossing. Congested layouts
fail explicitly, with no disconnected-label fallback for signal nets.
"""
from collections import defaultdict
import heapq
import math

GRID=1.27
def grid(p):
    q=tuple(round(v/GRID) for v in p)
    if any(abs(a*GRID-b)>1e-5 for a,b in zip(q,p)): raise ValueError('Off-grid library pin')
    return q
def mm(p): return tuple(round(v*GRID,6) for v in p)

def position(model):
    used=[]; pins={}; boxes={}; fields={}
    for index,e in enumerate(model['entries']):
        c=e['component']; x,y=c.get('at',[50.8+(index%5)*63.5,50.8+(index//5)*50.8]); a=c.get('rotation',0)
        angle=math.radians(a); transformed={}
        for num,p in e['symbol']['pins'].items():
            px,py=p['x'],p['y']
            at=(x+px*math.cos(angle)-py*math.sin(angle),y-px*math.sin(angle)-py*math.cos(angle))
            direction=math.radians(p['angle']+a)
            # Outward direction is opposite the native pin's body-facing vector.
            step=(round(-math.cos(direction)),round(math.sin(direction)))
            mapping=c['pins'][num]
            length=6 if isinstance(mapping,str) and model['nets'][mapping]['kind']=='power' else 3
            start=grid(at); end=(start[0]+step[0]*length,start[1]+step[1]*length)
            if any(not (15<=p[0]<=307 and 15<=p[1]<=211) for p in (start,end)):
                raise ValueError('Symbol pins/escapes exceed A3 layout capacity: '+c['reference'])
            pins[(c['reference'],num)]={'at':start,'escape':end,'step':step,'length':length,'mapping':mapping}
            transformed[num]=at
        points=list(transformed.values())+[(x,y)]
        xs=[p[0] for p in points];ys=[p[1] for p in points]
        # Interior pin envelope prevents paths through symbol bodies; pin escapes are reserved separately.
        box=(min(xs)+.63,min(ys)+.63,max(xs)-.63,max(ys)-.63)
        if box[0]>box[2]:box=(x-1.9,box[1],x+1.9,box[3])
        if box[1]>box[3]:box=(box[0],y-1.9,box[2],y+1.9)
        if e['virtual']:box=(x-1.9,y-1.9,x+1.9,y+1.9)
        ref=c['reference']
        # Put fields to right of ordinary two-pin vertical symbols, above ICs.
        if len(points)<=3 and max(xs)-min(xs)<2:
            fields[ref]=[(x+5.08,y-1.27),(x+5.08,y+1.27)]
        elif model.get('hierarchical_layout') and len(transformed)==3:
            fields[ref]=[(max(xs)+10.16,y-3.81),(max(xs)+10.16,y)]
        elif len(transformed)>4:
            if model.get('hierarchical_layout'):
                fields[ref]=[(x,min(ys)-10.16),(x,min(ys)-6.35)]
            else:
                fields[ref]=[(max(xs)+6.35,y-7.62),(max(xs)+6.35,y-5.08)]
        else:
            fields[ref]=[(x,min(ys)-6.35),(x,min(ys)-3.81)]
        for other,b in used:
            if not (box[2]+5.08<b[0] or b[2]+5.08<box[0] or box[3]+5.08<b[1] or b[3]+5.08<box[1]):
                raise ValueError('Symbol envelopes overlap: '+ref+'/'+other)
        used.append((ref,box))
        # The drawn body reaches past its first and last pin row, and past the middle of a one-sided connector.
        # A wire there looks joined to a pin, so block the whole body.
        if model.get('hierarchical_layout') and len(transformed)>3 and all(p['step'][1]==0 for k,p in pins.items() if k[0]==ref):
            box=(min(box[0],x-1.9),min(ys)-3.81,max(box[2],x+1.9),max(ys)+3.81)
        boxes[ref]=box;e['at']=(x,y);e['fields']=fields[ref]
    return pins,boxes,fields

def route(model):
    errors=[]
    for order in ('fanin','short','long'):
        try:return _route(model,order)
        except ValueError as exc:
            if not str(exc).startswith('No clean orthogonal'):raise
            errors.append(str(exc))
    raise ValueError('; '.join(errors)+' (three deterministic route-order attempts)')

def _route(model,order):
    pins,boxes,fields=position(model)
    blocked=set()
    for b in boxes.values():
        for x in range(math.ceil(b[0]/GRID),math.floor(b[2]/GRID)+1):
            for y in range(math.ceil(b[1]/GRID),math.floor(b[3]/GRID)+1): blocked.add((x,y))
    # Reserve readable text space as routing obstacles.
    for ref,pair in fields.items():
        c=next(e['component'] for e in model['entries'] if e['component']['reference']==ref)
        for index,(fx,fy) in enumerate(pair):
            width=max(3,math.ceil(len(c['reference' if index==0 else 'value'])*.42)) if model.get('hierarchical_layout') else None
            for x in range(round(fx/GRID)-(width if width else 2),round(fx/GRID)+(width+1 if width else 9)):
                for y in range(round(fy/GRID)-1,round(fy/GRID)+2):blocked.add((x,y))
    # A foreign wire through a supply label's flag looks joined to it.
    if model.get('hierarchical_layout'):
        for p in pins.values():
            m=p['mapping']
            if isinstance(m,str) and model['nets'][m]['kind']=='power':
                for k in range(1,math.ceil(len(m)*.75)+3):blocked.add((p['escape'][0]+p['step'][0]*k,p['escape'][1]+p['step'][1]*k))
    owners={}; segments=defaultdict(set); labels=[]; nc=[]
    def edge(a,b): return tuple(sorted((a,b)))
    for key,p in pins.items():
        mapping=p['mapping']; start=p['at']; sx,sy=p['step']
        if isinstance(mapping,dict):nc.append(start); owners[start]='NC'; continue
        for k in range(p['length']+1):
            at=(start[0]+sx*k,start[1]+sy*k)
            if at in owners and owners[at]!=mapping:raise ValueError('Overlapping pin escapes')
            owners[at]=mapping
            if k: segments[mapping].add(edge((at[0]-sx,at[1]-sy),at))
        if model['nets'][mapping]['kind']=='power' or (mapping in model.get('external_nets',set()) and len(model['endpoints'][mapping])==1): labels.append((mapping,p['escape']))
    reserved=set(owners);crossings=set()
    def path(start,targets,net):
        foreign=defaultdict(set)
        for other,edges in segments.items():
            if other==net:continue
            for a,b in edges:foreign[a].add(b);foreign[b].add(a)
        def crossing_allowed(p,step):
            if p in reserved or p in crossings:return False
            neighbours=foreign[p]
            if len(neighbours)!=2:return False
            a,b=neighbours
            return (a[0]==p[0]==b[0] and step[1]==0) or (a[1]==p[1]==b[1] and step[0]==0)
        def heuristic(p):return min(abs(p[0]-t[0])+abs(p[1]-t[1]) for t in targets)
        heap=[(heuristic(start),0,start,(0,0))];dist={(start,(0,0)):0};prev={}
        while heap:
            _,cost,p,last=heapq.heappop(heap)
            state=(p,last)
            if cost!=dist.get(state):continue
            if p in targets and p not in crossings and owners.get(p,net)==net:
                result=[state]
                while result[-1]!=(start,(0,0)):result.append(prev[result[-1]])
                return [s[0] for s in result[::-1]]
            for dx,dy in ((1,0),(0,1),(-1,0),(0,-1)):
                q=(p[0]+dx,p[1]+dy)
                if not (15<=q[0]<=307 and 15<=q[1]<=211):continue
                step=(dx,dy)
                if owners.get(p,net)!=net and step!=last:continue
                cross=q in owners and owners[q]!=net
                if cross and not crossing_allowed(q,step):continue
                if q in blocked and owners.get(q)!=net:continue
                new=cost+10+(3 if last!=(0,0) and last!=step else 0)+(40 if cross else 0)
                target=(q,step)
                if new<dist.get(target,10**12):
                    dist[target]=new;prev[target]=state;heapq.heappush(heap,(new+10*heuristic(q),new,q,step))
        raise ValueError('No clean orthogonal wire route for '+net+'; change placement or add sheet support')
    signal=[net for net in model['nets'] if model['nets'][net]['kind']=='signal'
            and (net not in model.get('external_nets',set()) or len(model['endpoints'][net])>=2)]
    if order=='fanin':signal.sort(key=lambda net:(-len(model['endpoints'][net]),net))
    elif order=='short':signal.sort(key=lambda net:(len(model['endpoints'][net]),net))
    else:
        def span(net):
            ends=[p['escape'] for p in pins.values() if p['mapping']==net]
            return sum(max(p[i] for p in ends)-min(p[i] for p in ends) for i in (0,1))
        signal.sort(key=lambda net:(-span(net),net))
    for net in signal:
        ends=sorted((p['escape'] for p in pins.values() if p['mapping']==net),key=lambda p:(p[1],p[0]))
        tree={ends[0]}
        for endpoint in ends[1:]:
            points=path(endpoint,tree,net)
            for a,b in zip(points,points[1:]):segments[net].add(edge(a,b))
            for p in points:
                if p in owners and owners[p]!=net:crossings.add(p)
                else:owners[p]=net
            tree.update(p for p in points if p not in crossings)
        labels.append((net,ends[0]))
    # Merge collinear graph edges, stopping at every branch; native junction dots at degree >=3.
    wires=[];junctions=[]
    for net,edges in segments.items():
        adjacency=defaultdict(set)
        for a,b in edges:adjacency[a].add(b);adjacency[b].add(a)
        protected={p['at'] for p in pins.values() if p['mapping']==net}|{p for name,p in labels if name==net}
        # A route can join the middle of an already-reserved escape. Trim the
        # unused escape tip rather than leaving a native dangling-wire warning.
        leaves=[p for p,ns in adjacency.items() if len(ns)==1 and p not in protected]
        while leaves:
            p=leaves.pop()
            if len(adjacency[p])!=1 or p in protected:continue
            q=next(iter(adjacency[p]));adjacency[p].remove(q);adjacency[q].remove(p)
            if len(adjacency[q])==1 and q not in protected:leaves.append(q)
        adjacency={p:ns for p,ns in adjacency.items() if ns}
        critical={p for p,ns in adjacency.items() if len(ns)!=2 or len({q[0] for q in ns})==2 and len({q[1] for q in ns})==2}
        # Native KiCad must see an explicit segment endpoint at every pin and
        # label attachment, even when graph edges continue straight through it.
        critical.update(p for p in protected if p in adjacency)
        junctions.extend(p for p,ns in adjacency.items() if len(ns)>=3)
        visited=set()
        for a in sorted(critical):
            for b in sorted(adjacency[a]):
                if edge(a,b) in visited:continue
                current,previous=b,a;visited.add(edge(a,b))
                while current not in critical:
                    nxt=next(p for p in adjacency[current] if p!=previous)
                    visited.add(edge(current,nxt));previous,current=current,nxt
                wires.append((net,mm(a),mm(current)))
    return {'pins':pins,'wires':wires,'junctions':[mm(p) for p in junctions],
            'labels':[(name,mm(p)) for name,p in labels],'no_connects':[mm(p) for p in nc],
            'crossings_without_junctions':[mm(p) for p in sorted(crossings)]}
