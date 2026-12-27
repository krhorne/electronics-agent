"""Native worker; invoked only with KiCad's ABI-compatible bundled Python (host.PYTHON)."""
import argparse
import json
from pathlib import Path
import sys
from uuid import UUID, uuid5

import pcbnew as p
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.kicad_cli.host import require_native  # noqa: E402

NAMESPACE = UUID("cb7a44d5-acaf-459b-aad2-2a0927899d75")


def stable_id(item, name):
    item.SetUuid(p.KIID(str(uuid5(NAMESPACE, name))))


def mm(value):
    return p.FromMM(value)


def vector(x, y):
    return p.VECTOR2I(mm(x), mm(y))


def bbox(fp):
    box = fp.GetBoundingBox(False, False)
    return [p.ToMM(box.GetLeft()), p.ToMM(box.GetTop()),
            p.ToMM(box.GetRight()), p.ToMM(box.GetBottom())]


def geometry(board, settings):
    x, y = settings["origin_mm"]
    width, height = settings["size_mm"]
    margin, gap = settings["edge_clearance_mm"], settings["footprint_gap_mm"]
    boxes = {fp.GetReference(): bbox(fp) for fp in board.GetFootprints()}
    for ref, (left, top, right, bottom) in boxes.items():
        if left < x + margin or top < y + margin or right > x + width - margin or bottom > y + height - margin:
            raise ValueError(f"Footprint board-edge clearance violation: {ref}")
    refs = sorted(boxes)
    for i, ref in enumerate(refs):
        a = boxes[ref]
        for other in refs[i+1:]:
            b = boxes[other]
            if not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1]):
                raise ValueError(f"Footprint overlap/gap violation: {ref}, {other}")
    return boxes


def inspect(board, plan):
    if board.GetCopperLayerCount() != 2 or len(list(board.GetTracks())) or len(list(board.Zones())):
        raise ValueError("Stage 1 requires exactly two copper layers and no tracks/vias/zones")
    expected = {c["reference"]: c for c in plan["components"]}
    association = {}
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if ref not in expected or ref in association:
            raise ValueError("Unexpected or duplicate footprint")
        comp = expected[ref]
        match = board.FindFootprintByPath(p.KIID_PATH(comp["path"]))
        if match is None or match.m_Uuid.AsString() != fp.m_Uuid.AsString() or fp.GetPath().AsString() != comp["path"]:
            raise ValueError(f"Native schematic symbol path lookup failed: {ref}")
        if fp.GetFPIDAsString() != comp["footprint"] or fp.GetValue() != comp["value"]:
            raise ValueError(f"Footprint identity mismatch: {ref}")
        pads = {pad.GetNumber(): pad.GetNetname() for pad in fp.Pads()}
        if pads != comp["pad_nets"] or len(list(fp.Pads())) != len(pads):
            raise ValueError(f"Native pad net/number mismatch: {ref}")
        position = fp.GetPosition()
        actual = [p.ToMM(position.x), p.ToMM(position.y), fp.GetOrientationDegrees() % 360]
        if any(abs(a-b) > 1e-6 for a,b in zip(actual, comp["placement"])):
            raise ValueError(f"Placement mismatch: {ref}")
        association[ref] = {"path": fp.GetPath().AsString(), "native_lookup_matches_uuid": True,
                            "footprint_uuid": fp.m_Uuid.AsString(), "sheetfile": fp.GetSheetfile(),
                            "placement": actual, "pads": pads}
    if set(association) != set(expected):
        raise ValueError("Missing footprint")
    return {"pcbnew_version": p.GetBuildVersion(), "python": sys.version,
            "native_association": association, "bounds_mm": geometry(board, plan["board"]),
            "copper_layers": 2, "tracks_vias": 0, "zones": 0}


def create(plan, output):
    require_native(p)
    if output.exists():
        raise ValueError("Refusing to overwrite native PCB")
    board = p.BOARD()
    stable_id(board,"board/" + plan["name"])
    board.SetCopperLayerCount(2)
    board.GetDesignSettings().SetBoardThickness(mm(plan["board"]["thickness_mm"]))
    board.SetFileName(str(output.resolve()))
    nets = {}
    for name in sorted({net for c in plan["components"] for net in c["pad_nets"].values()}):
        net = p.NETINFO_ITEM(board, name)
        board.Add(net)
        nets[name] = net
    for comp in sorted(plan["components"], key=lambda c:c["reference"]):
        library, name = comp["footprint"].split(":")
        fp = p.FootprintLoad(str(Path(plan["footprint_root"]) / (library + ".pretty")), name)
        if fp is None:
            raise ValueError(f"Installed footprint not found: {comp['footprint']}")
        numbers = [pad.GetNumber() for pad in fp.Pads()]
        if len(numbers) != len(set(numbers)) or set(numbers) != set(comp["pad_nets"]):
            raise ValueError(f"Footprint-pad-to-symbol-pin mismatch: {comp['reference']}")
        fp.SetFPID(p.LIB_ID(library,name))
        fp.SetReference(comp["reference"])
        fp.SetValue(comp["value"])
        fp.SetPath(p.KIID_PATH(comp["path"]))
        fp.SetSheetfile(comp["sheetfile"])
        fp.SetSheetname(comp["sheetname"])
        fp.SetFilters(comp["filters"])
        fp.SetField("Datasheet", "")
        fp.SetField("Description", "")
        stable_id(fp, "footprint/" + comp["path"])
        # PCB_POINT is not wrapped by this SWIG build. Native non-electrical point
        # UUIDs may vary; placement/geometry/nets and all exposed item UUIDs are stable.
        for index, item in enumerate([*fp.Pads(), *fp.GraphicalItems(), *fp.GetFields()]):
            stable_id(item, comp["path"] + "/item/" + str(index))
        for pad in fp.Pads():
            pad.SetNet(nets[comp["pad_nets"][pad.GetNumber()]])
            pad.SetPinType(comp["pin_types"][pad.GetNumber()])
            pad.SetPinFunction(comp["pin_names"][pad.GetNumber()])
        board.Add(fp)
        x,y,angle = comp["placement"]
        fp.SetPosition(vector(x,y))
        fp.SetOrientationDegrees(angle)
    x,y = plan["board"]["origin_mm"]
    w,h = plan["board"]["size_mm"]
    corners = [(x,y),(x+w,y),(x+w,y+h),(x,y+h)]
    for i,start in enumerate(corners):
        edge = p.PCB_SHAPE(board)
        edge.SetShape(p.SHAPE_T_SEGMENT)
        edge.SetLayer(p.Edge_Cuts)
        edge.SetStart(vector(*start))
        edge.SetEnd(vector(*corners[(i+1)%4]))
        edge.SetWidth(mm(.05))
        stable_id(edge,"outline/"+str(i))
        board.Add(edge)
    board.BuildConnectivity()
    geometry(board,plan["board"])
    p.SaveBoard(str(output),board)
    # Verify through native deserialization, not only in-memory construction.
    return inspect(p.LoadBoard(str(output)),plan)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("create","inspect"))
    parser.add_argument("plan")
    parser.add_argument("board")
    parser.add_argument("--result",required=True)
    args=parser.parse_args()
    try:
        plan=json.loads(Path(args.plan).read_text(encoding="utf-8"))
        result=create(plan,Path(args.board)) if args.action=="create" else inspect(p.LoadBoard(args.board),plan)
        Path(args.result).write_text(json.dumps(result,indent=2),encoding="utf-8")
        print(json.dumps(result,indent=2))
        return 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
