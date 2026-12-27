"""Independent saved-schematic wire graph for virtual symbols omitted by XML."""
import math
from tools.schematic.sexpr import child,children

def verify_virtual(tree,model):
    points=set();segments=[];labels=[];terminals={}
    def point(values):return tuple(round(float(v),6) for v in values)
    for wire in children(tree,'wire'):
        a,b=[point(p[1:3]) for p in children(child(wire,'pts'),'xy')]
        if a[0]!=b[0] and a[1]!=b[1]:raise ValueError('Nonorthogonal native wire')
        segments.append((a,b));points.update((a,b))
    for label in children(tree,'label')+children(tree,'global_label'):
        p=point(child(label,'at')[1:3]);points.add(p);labels.append((p,label[1]))
    for junction in children(tree,'junction'):points.add(point(child(junction,'at')[1:3]))
    entries={e['component']['reference']:e for e in model['entries']}
    for instance in children(tree,'symbol'):
        ref=next(p[2] for p in children(instance,'property') if p[1]=='Reference')
        x,y,a=map(float,child(instance,'at')[1:]);rad=math.radians(a)
        for number,pin in entries[ref]['symbol']['pins'].items():
            px,py=pin['x'],pin['y']
            p=point((x+px*math.cos(rad)-py*math.sin(rad),y-px*math.sin(rad)-py*math.cos(rad)))
            points.add(p);terminals[(ref,number)]=p
    parent={p:p for p in points}
    def find(p):
        while parent[p]!=p:parent[p]=parent[parent[p]];p=parent[p]
        return p
    def union(a,b):parent[find(a)]=find(b)
    for a,b in segments:
        # Only actual ends/labels/pins/junctions create graph vertices. Straight
        # interior wire crossings without dots therefore remain separate nets.
        on=[p for p in points if min(a[0],b[0])<=p[0]<=max(a[0],b[0]) and min(a[1],b[1])<=p[1]<=max(a[1],b[1])]
        for p in on:union(a,p)
    groups={}
    for p,name in labels:groups.setdefault(find(p),set()).add(name)
    count=0
    for ref,e in entries.items():
        if not e['virtual']:continue
        for number,net in e['component']['pins'].items():
            names=groups.get(find(terminals[(ref,number)]),set())
            if names!={net}:raise ValueError('Native virtual power symbol connectivity mismatch: '+ref)
            count+=1
    return {'virtual_endpoints':count,'method':'Independent saved-file wire/label graph; no crossing junction inference'}
