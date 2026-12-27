"""Run through KiCad's own Python (host.PYTHON); real native pad extraction and trace IO."""
import argparse
import json
from pathlib import Path
import sys
from uuid import UUID,uuid5

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import pcbnew as p
from tools.kicad_cli.host import require_native
from tools.routing.engine import route,RoutingError


def xy(point):
    return [p.ToMM(point.x),p.ToMM(point.y)]


def box(item):
    b=item.GetBoundingBox(False,False) if isinstance(item,p.FOOTPRINT) else item.GetBoundingBox()
    return [p.ToMM(b.GetLeft()),p.ToMM(b.GetTop()),p.ToMM(b.GetRight()),p.ToMM(b.GetBottom())]


def model(board):
    try:require_native(p)
    except ValueError as exc:raise RoutingError(str(exc)) from exc
    if list(board.Zones()):
        raise RoutingError("Zones/rule areas are unsupported; no zones will be changed")
    edges=[]
    for item in board.GetDrawings():
        if item.GetLayer() in (p.F_Cu,p.B_Cu):
            raise RoutingError("Unnetted copper drawings are unsupported obstacles")
        if item.GetLayer()==p.Edge_Cuts:
            if item.GetShape()!=p.SHAPE_T_SEGMENT:
                raise RoutingError("Only rectangular line outlines supported")
            edges.append((xy(item.GetStart()),xy(item.GetEnd())))
    if len(edges)!=4:
        raise RoutingError("Expected a four-segment rectangular outline")
    points=[tuple(v) for edge in edges for v in edge]
    x0,y0=min(v[0] for v in points),min(v[1] for v in points)
    x1,y1=max(v[0] for v in points),max(v[1] for v in points)
    from collections import Counter
    counts=Counter(points)
    if set(points)!={(x0,y0),(x1,y0),(x1,y1),(x0,y1)} or set(counts.values())!={2} or any(a[0]!=b[0] and a[1]!=b[1] for a,b in edges):
        raise RoutingError("Outline is open, ambiguous or nonrectangular")
    pads=[]; footprints={}; identities={}
    for fp in board.GetFootprints():
        ref=fp.GetReference()
        if fp.GetLayer()!=p.F_Cu or round(fp.GetOrientationDegrees()%360,6)!=0:
            raise RoutingError("Current independent verification requires unrotated front-side footprints")
        if ref in identities:
            raise RoutingError("Duplicate references")
        for graphic in fp.GraphicalItems():
            if graphic.GetLayer() in (p.F_Cu,p.B_Cu):
                raise RoutingError("Footprint copper graphics/net-ties are unsupported")
        footprints[ref]=box(fp)
        identities[ref]={"uuid":fp.m_Uuid.AsString(),"path":fp.GetPath().AsString(),"value":fp.GetValue(),
                          "library":fp.GetFPIDAsString(),"position":xy(fp.GetPosition()),"orientation":fp.GetOrientationDegrees(),
                          "native_path_matches":board.FindFootprintByPath(fp.GetPath()).m_Uuid.AsString()==fp.m_Uuid.AsString()}
        for pad in fp.Pads():
            if pad.GetShape() not in (p.PAD_SHAPE_CIRCLE,p.PAD_SHAPE_RECT) or round(pad.GetOrientationDegrees()%90,6)!=0:
                raise RoutingError("Only circular/axis-aligned rectangular pads supported")
            if not pad.IsOnLayer(p.F_Cu):
                raise RoutingError("All endpoints must have front copper access")
            drill=xy(pad.GetDrillSize())
            if abs(drill[0]-drill[1])>1e-7:
                raise RoutingError("Slotted pad drills unsupported")
            pads.append({"key":ref+"."+pad.GetNumber(),"reference":ref,"number":pad.GetNumber(),
                         "uuid":pad.m_Uuid.AsString(),"net":pad.GetNetname(),"center":xy(pad.GetPosition()),
                         "box":box(pad),"shape":"circle" if pad.GetShape()==p.PAD_SHAPE_CIRCLE else "rect",
                         "drill_mm":drill[0],"clearance_mm":p.ToMM(pad.GetOwnClearance(p.F_Cu))})
    if len({pad["key"] for pad in pads})!=len(pads):
        raise RoutingError("Duplicate pad numbers unsupported")
    tracks=[]
    for t in board.GetTracks():
        if t.Type()!=p.PCB_TRACE_T or t.GetLayer()!=p.F_Cu:
            raise RoutingError("Existing vias/arcs/second-layer copper unsupported")
        a,b=xy(t.GetStart()),xy(t.GetEnd())
        if a[0]!=b[0] and a[1]!=b[1]:
            raise RoutingError("Existing nonorthogonal copper unsupported")
        tracks.append({"uuid":t.m_Uuid.AsString(),"start":a,"end":b,"net":t.GetNetname(),"width":p.ToMM(t.GetWidth()),"layer":"F.Cu"})
    d=board.GetDesignSettings()
    return {"outline":[x0,y0,x1,y1],"pads":pads,"footprints":footprints,"identities":identities,"tracks":tracks,
            "native_constraints":{"min_track_width_mm":p.ToMM(d.m_TrackMinWidth),
               "clearance_mm":max([p.ToMM(d.m_MinClearance)]+[pad["clearance_mm"] for pad in pads]),
               "edge_clearance_mm":p.ToMM(d.m_CopperEdgeClearance)}}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("source");parser.add_argument("output")
    parser.add_argument("--config",required=True);parser.add_argument("--report",required=True)
    args=parser.parse_args()
    output=Path(args.output)
    try:
        if output.exists():
            raise RoutingError("Refusing to overwrite routed PCB")
        board=p.LoadBoard(str(Path(args.source).resolve()))
        before=model(board)
        result=route(before,json.loads(Path(args.config).read_text(encoding="utf-8")))
        # No source or output is saved until every required path was found.
        for i,segment in enumerate(result["segments"]):
            t=p.PCB_TRACK(board)
            t.SetStart(p.VECTOR2I(*(p.FromMM(v) for v in segment["start"])))
            t.SetEnd(p.VECTOR2I(*(p.FromMM(v) for v in segment["end"])))
            t.SetWidth(p.FromMM(segment["width"]))
            t.SetLayer(p.F_Cu)
            t.SetNet(board.FindNet(segment["net"]))
            t.SetUuid(p.KIID(str(uuid5(UUID("ea73234e-9efc-46c7-95ab-a611b418dbab"),json.dumps(segment,sort_keys=True)+str(i)))))
            board.Add(t)
        board.BuildConnectivity()
        p.SaveBoard(str(output),board)
        reloaded=p.LoadBoard(str(output));reloaded.BuildConnectivity()
        after=model(reloaded)
        if before["identities"]!=after["identities"] or before["pads"]!=after["pads"]:
            raise RoutingError("Native save/reload altered footprint identity or pad connectivity")
        result.update(source_model=before,saved_model=after,native_unconnected_count=reloaded.GetConnectivity().GetUnconnectedCount(False))
        Path(args.report).write_text(json.dumps(result,indent=2),encoding="utf-8")
        print(json.dumps({"segments":len(result["segments"]),"native_unconnected":result["native_unconnected_count"]}))
        return 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
