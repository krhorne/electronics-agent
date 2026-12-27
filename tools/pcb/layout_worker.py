"""Worker in KiCad's own Python (host.PYTHON): placed, ruled, unrouted multilayer board.

Builds the outline, footprints (schematic-linked), board-only mounting holes, copper zones and rule areas
(keepouts), fills the zones, saves and reloads, then reports native geometry for independent checking.
It adds no tracks or vias. Invoked only by tools/pcb/layout.py.
"""
import json
from pathlib import Path
import sys

import pcbnew as p
from worker import stable_id, mm, vector, require_native

LAYERS = {"F.Cu": p.F_Cu, "In1.Cu": p.In1_Cu, "In2.Cu": p.In2_Cu, "B.Cu": p.B_Cu}


def rect_outline(zone, rect, polygon=None):
    x0, y0, x1, y1 = rect or (0, 0, 0, 0)
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in polygon or ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        outline.Append(mm(x), mm(y))


def board_net(name):
    """KiCad names an unconnected pin's net after the pin and escapes a '/' in it; sheet paths keep theirs."""
    return name.replace("/", "{slash}") if name.startswith("unconnected-(") else name


def load_fp(directory, fpid):
    library, name = fpid.split(":")
    fp = p.FootprintLoad(str(Path(directory) / (library + ".pretty")), name)
    if fp is None:
        raise ValueError(f"Footprint not found: {fpid} in {directory}")
    fp.SetFPID(p.LIB_ID(library, name))
    return fp


def courtyard(fp):
    poly = fp.GetCourtyard(p.F_CrtYd)
    box = poly.BBox() if poly.OutlineCount() else fp.GetBoundingBox(False, False)
    return [p.ToMM(box.GetLeft()), p.ToMM(box.GetTop()), p.ToMM(box.GetRight()), p.ToMM(box.GetBottom())]


def build(plan, spec, output):
    require_native(p)
    if output.exists():
        raise ValueError("Refusing to overwrite native PCB")
    board = p.BOARD()
    stable_id(board, "board/" + spec["name"])
    layers = spec["board"]["copper_layers"]
    if layers != 4:
        raise ValueError("This worker supports exactly four copper layers")
    board.SetCopperLayerCount(layers)
    ds = board.GetDesignSettings()
    ds.SetBoardThickness(mm(spec["board"]["thickness_mm"]))
    rules = spec["rules"]
    ds.m_TrackMinWidth = mm(rules["min_track_width"])
    ds.m_MinClearance = mm(rules["min_clearance"])
    ds.m_ViasMinSize = mm(rules["min_via_diameter"])
    ds.m_MinThroughDrill = mm(rules["min_through_hole_diameter"])
    ds.m_ViasMinAnnularWidth = mm(rules["min_via_annular_width"])
    ds.m_HoleClearance = mm(rules["min_hole_clearance"])
    ds.m_HoleToHoleMin = mm(rules["min_hole_to_hole"])
    ds.m_CopperEdgeClearance = mm(rules["min_copper_edge_clearance"])
    board.SetFileName(str(output.resolve()))
    nets = {}
    for name in sorted({n for c in plan["components"] for n in c["pad_nets"].values()}):
        net = p.NETINFO_ITEM(board, board_net(name))
        board.Add(net)
        nets[name] = net
    placements = spec["placements"]
    for comp in sorted(plan["components"], key=lambda c: c["reference"]):
        fp = load_fp(comp["footprint_dir"], comp["footprint"])
        # Unnumbered pads are paste/aperture pads (no electrical pin); they carry no net.
        numbers = [pad.GetNumber() for pad in fp.Pads() if pad.GetNumber()]
        if set(numbers) != set(comp["pad_nets"]):
            raise ValueError(f"Footprint-pad-to-symbol-pin mismatch: {comp['reference']}")
        fp.SetReference(comp["reference"])
        fp.SetValue(comp["value"])
        fp.SetPath(p.KIID_PATH(comp["path"]))
        fp.SetSheetfile(comp["sheetfile"])
        fp.SetSheetname(comp["sheetname"])
        fp.SetFilters(comp["filters"])
        fp.SetField("Datasheet", "")
        fp.SetField("Description", "")
        stable_id(fp, "footprint/" + comp["path"])
        for index, item in enumerate([*fp.Pads(), *fp.GraphicalItems(), *fp.GetFields()]):
            stable_id(item, comp["path"] + "/item/" + str(index))
        for pad in fp.Pads():
            if not pad.GetNumber():
                continue
            pad.SetNet(nets[comp["pad_nets"][pad.GetNumber()]])
            pad.SetPinType(comp["pin_types"][pad.GetNumber()])
            pad.SetPinFunction(comp["pin_names"][pad.GetNumber()])
        board.Add(fp)
        x, y, angle = placements[comp["reference"]]
        fp.SetPosition(vector(x, y))
        fp.SetOrientationDegrees(angle)
    for hole in spec["mounting_holes"]:
        fp = load_fp(hole["footprint_dir"], hole["footprint"])
        fp.SetReference(hole["ref"])
        fp.SetValue(hole["footprint"].split(":")[1])
        fp.SetBoardOnly(True)
        fp.SetExcludedFromBOM(True)
        fp.SetExcludedFromPosFiles(True)
        fp.Reference().SetVisible(False)  # mechanical hole: no designator on silk
        stable_id(fp, "mounting/" + hole["ref"])
        for index, item in enumerate([*fp.Pads(), *fp.GraphicalItems(), *fp.GetFields()]):
            stable_id(item, "mounting/" + hole["ref"] + "/item/" + str(index))
        board.Add(fp)
        fp.SetPosition(vector(*hole["at"]))
    x, y = spec["board"]["origin_mm"]
    w, h = spec["board"]["size_mm"]
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    for i, start in enumerate(corners):
        edge = p.PCB_SHAPE(board)
        edge.SetShape(p.SHAPE_T_SEGMENT)
        edge.SetLayer(p.Edge_Cuts)
        edge.SetStart(vector(*start))
        edge.SetEnd(vector(*corners[(i + 1) % 4]))
        edge.SetWidth(mm(.05))
        stable_id(edge, "outline/" + str(i))
        board.Add(edge)
    for i, z in enumerate(spec["zones"]):
        zone = p.ZONE(board)
        zone.SetLayer(LAYERS[z["layer"]])
        zone.SetNetCode(nets[z["net"]].GetNetCode())
        rect_outline(zone, z.get("rect"), z.get("polygon"))
        zone.SetIslandRemovalMode(p.ISLAND_REMOVAL_MODE_NEVER)
        zone.SetMinThickness(mm(z.get("min_width", 0.25)))
        zone.SetLocalClearance(mm(z.get("clearance", 0.3)))
        zone.SetZoneName(z["name"])
        zone.SetAssignedPriority(int(z.get("priority", 0)))
        stable_id(zone, "zone/" + str(i))
        board.Add(zone)
    all_cu = p.LSET.AllCuMask(layers)
    for i, k in enumerate(spec["keepouts"]):
        zone = p.ZONE(board)
        zone.SetIsRuleArea(True)
        zone.SetLayerSet(all_cu)
        rect_outline(zone, k["rect"])
        zone.SetDoNotAllowTracks(not k.get("tracks", False))  # "tracks": true allows them (no vias, no fill)
        zone.SetDoNotAllowVias(True)
        zone.SetDoNotAllowZoneFills(True)
        zone.SetDoNotAllowPads(False)
        zone.SetDoNotAllowFootprints(False)
        zone.SetZoneName(k["name"])
        stable_id(zone, "keepout/" + str(i))
        board.Add(zone)
    silk = tidy_silk(board, spec["silkscreen"]) if spec.get("silkscreen") else None
    board.BuildConnectivity()
    p.ZONE_FILLER(board).Fill(board.Zones())
    p.SaveBoard(str(output), board)
    result = report(p.LoadBoard(str(output)), plan, spec)
    result["silkscreen"] = silk
    return result


def _box(b, grow=0.0):
    return (p.ToMM(b.GetLeft()) - grow, p.ToMM(b.GetTop()) - grow, p.ToMM(b.GetRight()) + grow,
            p.ToMM(b.GetBottom()) + grow)


def _hit(a, b):
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def tidy_silk(board, settings):
    """Move and resize reference designators on F.SilkS so they clear pads (plus mask margin), every silkscreen
    graphic, each other and the board edge. Footprints are not moved. A designator with no clear spot is hidden
    on silk (it stays on F.Fab as ${REFERENCE}) and listed."""
    pad_margin, gap = settings["pad_margin_mm"], settings["gap_mm"]
    edge = _box(board.GetBoardEdgesBoundingBox(), -settings["edge_margin_mm"])
    obstacles = []
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            obstacles.append(_box(pad.GetBoundingBox(), pad_margin))
        for item in fp.GraphicalItems():
            if item.GetLayer() == p.F_SilkS and item.GetClass() != "PCB_TEXT":
                obstacles.append(_box(item.GetBoundingBox(), gap))
    placed, moved, hidden = [], {}, []
    fps = sorted((fp for fp in board.GetFootprints() if fp.Reference().IsVisible()),
                 key=lambda f: -(f.GetCourtyard(p.F_CrtYd).BBox().GetArea() if f.GetCourtyard(p.F_CrtYd).OutlineCount()
                                 else 0))
    for fp in fps:
        ref = fp.Reference()
        court = fp.GetCourtyard(p.F_CrtYd)
        l, t, r, b = _box(court.BBox() if court.OutlineCount() else fp.GetBoundingBox(False, False))
        cx, cy = (l + r) / 2, (t + b) / 2
        done = False
        tiers = [(h, m) for h in settings["heights_mm"] for m in (0.15,)]
        tiers += [(h, d) for h in settings.get("far_heights_mm", []) for d in settings.get("far_offsets_mm", [])]
        for height, m in tiers:
            ref.SetTextSize(p.VECTOR2I(mm(height), mm(height)))
            ref.SetTextThickness(mm(settings["thickness_mm"]))
            for angle, side in ((0, "above"), (0, "below"), (0, "inside"), (90, "left"), (90, "right"),
                                (0, "above-left"), (0, "above-right"), (0, "below-left"), (0, "below-right")):
                ref.SetTextAngleDegrees(angle)
                ref.SetPosition(vector(cx, cy))
                bl, bt, br, bb = _box(ref.GetBoundingBox())
                bw, bh = br - bl, bb - bt
                off_x, off_y = (bl + br) / 2 - cx, (bt + bb) / 2 - cy  # anchor-to-box-centre offset
                # Desired centre of the text box for each candidate spot around the courtyard.
                want = {"above": (cx, t - m - bh / 2), "below": (cx, b + m + bh / 2), "inside": (cx, cy),
                        "left": (l - m - bw / 2, cy), "right": (r + m + bw / 2, cy),
                        "above-left": (l + bw / 2, t - m - bh / 2), "above-right": (r - bw / 2, t - m - bh / 2),
                        "below-left": (l + bw / 2, b + m + bh / 2), "below-right": (r - bw / 2, b + m + bh / 2)}[side]
                x, y = want[0] - off_x, want[1] - off_y
                ref.SetPosition(vector(x, y))
                box = _box(ref.GetBoundingBox(), gap / 2)
                if box[0] < edge[0] or box[1] < edge[1] or box[2] > edge[2] or box[3] > edge[3]:
                    continue
                if any(_hit(box, o) for o in obstacles) or any(_hit(box, o) for o in placed):
                    continue
                placed.append(box)
                moved[fp.GetReference()] = {"height_mm": height, "angle": angle, "side": side, "offset_mm": m,
                                            "at": [round(x, 3), round(y, 3)]}
                done = True
                break
            if done:
                break
        if not done:
            ref.SetVisible(False)
            hidden.append(fp.GetReference())
    return {"placed": moved, "hidden_on_silk": sorted(hidden)}


def report(board, plan, spec):
    if board.GetCopperLayerCount() != spec["board"]["copper_layers"] or len(list(board.GetTracks())):
        raise ValueError("Saved board must have the requested copper layers and no tracks or vias")
    expected = {c["reference"]: c for c in plan["components"]}
    holes = {h["ref"] for h in spec["mounting_holes"]}
    fps, seen = {}, set()
    for fp in board.GetFootprints():
        ref = fp.GetReference()
        if ref in seen or (ref not in expected and ref not in holes):
            raise ValueError(f"Unexpected or duplicate footprint: {ref}")
        seen.add(ref)
        if ref in expected:
            comp = expected[ref]
            match = board.FindFootprintByPath(p.KIID_PATH(comp["path"]))
            if match is None or match.m_Uuid.AsString() != fp.m_Uuid.AsString():
                raise ValueError(f"Native schematic symbol path lookup failed: {ref}")
            pads = {pad.GetNumber(): pad.GetNetname() for pad in fp.Pads() if pad.GetNumber()}
            if pads != {k: board_net(v) for k, v in comp["pad_nets"].items()}:
                raise ValueError(f"Native pad net mismatch: {ref}")
        elif not fp.IsBoardOnly():
            raise ValueError(f"Mounting hole must be board-only: {ref}")
        pos = fp.GetPosition()
        fps[ref] = {"at": [p.ToMM(pos.x), p.ToMM(pos.y), fp.GetOrientationDegrees() % 360],
                    "courtyard": courtyard(fp), "board_only": fp.IsBoardOnly(),
                    "pads": [{"number": pad.GetNumber(), "net": pad.GetNetname(),
                              "at": [p.ToMM(pad.GetPosition().x), p.ToMM(pad.GetPosition().y)],
                              "size": [p.ToMM(pad.GetSize(p.F_Cu).x), p.ToMM(pad.GetSize(p.F_Cu).y)],
                              "angle": pad.GetOrientationDegrees() % 360,
                              "pth": pad.GetAttribute() == p.PAD_ATTRIB_PTH,
                              "npth": pad.GetAttribute() == p.PAD_ATTRIB_NPTH} for pad in fp.Pads()]}
    if seen != set(expected) | holes:
        raise ValueError("Missing footprint")
    zones = [{"name": z.GetZoneName(), "rule_area": z.GetIsRuleArea(), "net": z.GetNetname(),
              "layers": [board.GetLayerName(l) for l in z.GetLayerSet().CuStack()],
              "filled_area_mm2": 0 if z.GetIsRuleArea() else z.GetFilledArea() / 1e12}  # nm^2 -> mm^2
             for z in board.Zones()]
    return {"pcbnew_version": p.GetBuildVersion(), "python": sys.version, "copper_layers":
            board.GetCopperLayerCount(), "tracks_vias": 0, "footprints": fps, "zones": zones}


def main():
    plan_path, spec_path, board_path, result_path = map(Path, sys.argv[1:])
    plan = json.loads(plan_path.read_text())
    spec = json.loads(spec_path.read_text())
    result = build(plan, spec, board_path)
    result_path.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("Saved and reloaded", len(result["footprints"]), "footprints;", len(result["zones"]), "zones; no tracks.")


if __name__ == "__main__":
    main()
