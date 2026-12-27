"""A small neutral board for the tests that need a real one: an LED flasher with a 555, four layers, made new in each run. It is no product.

make(folder) draws the schematic from CIRCUIT with our own generator, reads its netlist and builds small.kicad_pcb from it with KiCad's Python: placed,
ground areas filled, and with the supply trace already drawn. Two faults of a kind the tools have to find are built in: the supply passes one single via
on its way to C3, and again one on the way back up. Everything else is left for the routers.
"""
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

NETS = {"VCC": "Supply", "GND": "Supply", "OUT": "Digital", "LED_A": "Digital", "DIS": "Analog", "THR": "Analog", "CV": "Analog"}
C, R = "Capacitor_SMD:C_0805_2012Metric", "Resistor_SMD:R_0805_2012Metric"
# name: symbol, value, footprint, {pin: net}, x and y on the board in mm, turned by
PARTS = {
    "J1": ("Connector_Generic:Conn_01x02", "Supply", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", {"1": "VCC", "2": "GND"}, 6, 10, 0),
    "U1": ("Timer:NE555D", "NE555D", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", {"1": "GND", "2": "THR", "3": "OUT", "4": "VCC", "5": "CV", "6": "THR", "7": "DIS", "8": "VCC"}, 20, 15, 0),
    "R1": ("Device:R", "10k", R, {"1": "VCC", "2": "DIS"}, 28, 10, 90),
    "R2": ("Device:R", "49.9k", R, {"1": "DIS", "2": "THR"}, 32, 15, 90),
    "R3": ("Device:R", "1k", R, {"1": "OUT", "2": "LED_A"}, 12, 22, 180),
    "C1": ("Device:C", "10uF", C, {"1": "THR", "2": "GND"}, 28, 20, 270),
    "C2": ("Device:C", "10nF", C, {"1": "CV", "2": "GND"}, 22, 22, 0),
    "C3": ("Device:C", "100nF", C, {"1": "VCC", "2": "GND"}, 22.5, 8, 0),
    "D1": ("Device:LED", "KT-0805R", "LED_SMD:LED_0805_2012Metric", {"1": "GND", "2": "LED_A"}, 6, 22, 0),
}
SIZE, ORIGIN = (40, 30), (50, 50)                                              # mm
# the supply: 12 mm of 1 mm trace on top, a via, 5 mm on the bottom, a via, then to C3 and to the two supply pins of U1
WIDTH = 1.0
DOWN, UP = (18, 10), (18, 5)
RULES = {"min_track_width": .15, "min_clearance": .15, "min_via_diameter": .6, "min_through_hole_diameter": .3}


def circuit():
    return {"schema_version": 2, "name": "small", "nets": [{"name": n, "kind": "power" if k == "Supply" else "signal"} for n, k in NETS.items()],
            "power_sources": [{"net": n, "reference": "J1", "pin": p, "reason": "Test board: the plug brings the supply"} for n, p in (("VCC", "1"), ("GND", "2"))],
            "components": [{"reference": r, "symbol": s, "value": v, "pins": pins, "footprint": {"library_id": f, "pad_to_pin": {p: p for p in pins}}}
                           for r, (s, v, f, pins, *_) in PARTS.items()]
            + [{"reference": f"#FLG{i}", "symbol": "power:PWR_FLAG", "value": "PWR_FLAG", "pins": {"1": n}, "footprint": None} for i, n in ((1, "VCC"), (2, "GND"))]}


def make(folder):
    """The path of the new board; its schematic and project file are beside it."""
    from tools.kicad_cli import KiCad, host
    from tools.pcb.layout import project_file
    from tools.schematic.library import Library
    from tools.synthesis.hierarchy import generate
    folder = Path(folder)
    tool = KiCad(log=str(folder / "small-board.jsonl"))
    base, native = host.share(tool.executable), folder / "small"
    names = [c["reference"] for c in circuit()["components"]]
    generate(circuit(), [{"name": "Flasher", "references": names, "notes": []}], native, base / "symbols", base / "footprints", project="small", title="Test board", banner="FOR TESTS ONLY")
    tool.netlist(native / "small.kicad_sch", folder / "small.xml")
    nets = {n.get("name"): n for n in ET.parse(folder / "small.xml").getroot().findall("nets/net")}
    kind = lambda net: NETS[net.rsplit("/", 1)[-1]]  # noqa: E731
    classes = [dict(name=k, track_width=w, clearance=.2, via_diameter=.6, via_drill=.3, nets=[n for n in nets if kind(n) == k]) for k, w in (("Supply", .4), ("Digital", .25), ("Analog", .25))]
    classes.append(dict(name="Default", track_width=.25, clearance=.2, via_diameter=.6, via_drill=.3, nets=[]))
    (native / "small.kicad_pro").write_text(json.dumps(project_file({"netclasses": classes, "rules": RULES}, "small"), indent=2), encoding="utf-8")
    r = subprocess.run([str(host.python(tool.executable)), "-B", str(Path(__file__).resolve()), str(folder / "small.xml"), str(base / "footprints"), str(native / "small.kicad_pcb")],
                       capture_output=True, text=True, timeout=120)
    if "made" not in r.stdout:
        raise RuntimeError(r.stderr[-1500:])
    return native / "small.kicad_pcb"


def draw(netlist, footprints, out):
    """Runs in KiCad's Python."""
    import pcbnew as p
    nm, at = p.FromMM, lambda x, y: p.VECTOR2I(p.FromMM(ORIGIN[0] + x), p.FromMM(ORIGIN[1] + y))
    b = p.LoadBoard(out) if Path(out).exists() else p.CreateEmptyBoard()
    b.SetCopperLayerCount(4)
    b.SetFileName(out)
    b.GetDesignSettings().SetAuxOrigin(at(0, SIZE[1]))
    root = ET.parse(netlist).getroot()
    nets, of_pin = {}, {}
    for n in root.findall("nets/net"):
        nets[n.get("name")] = net = p.NETINFO_ITEM(b, n.get("name"))
        b.Add(net)
        of_pin.update({(q.get("ref"), q.get("pin")): net for q in n.findall("node")})
    short = {n.rsplit("/", 1)[-1]: v for n, v in nets.items()}
    pads = {}
    for c in root.findall("components/comp"):
        ref, (lib, name) = c.get("ref"), c.findtext("footprint").split(":")
        f, (x, y, turn) = p.FootprintLoad(f"{footprints}/{lib}.pretty", name), PARTS[c.get("ref")][4:]
        f.SetFPID(p.LIB_ID(lib, name))
        f.SetReference(ref)
        f.SetValue(c.findtext("value"))
        f.SetPath(p.KIID_PATH(c.find("sheetpath").get("tstamps").rstrip("/") + "/" + c.findtext("tstamps").split()[0]))
        b.Add(f)
        f.SetPosition(at(x, y))
        f.SetOrientationDegrees(turn)
        for q in f.Pads():
            if (ref, q.GetNumber()) in of_pin:
                q.SetNet(of_pin[ref, q.GetNumber()])
                pads[ref, q.GetNumber()] = q.GetPosition()
    for i, (x, y) in enumerate(((2, 27), (38, 3)), 1):                          # JLCPCB's tooling holes, in opposite corners
        f = p.FOOTPRINT(b)
        f.SetReference(f"TH{i}")
        f.SetFPID(p.LIB_ID("small", "Tooling_1.152"))                           # Freerouting's result cannot be read back with a nameless part
        f.Reference().SetVisible(False)
        f.SetAttributes(p.FP_BOARD_ONLY | p.FP_EXCLUDE_FROM_POS_FILES | p.FP_EXCLUDE_FROM_BOM)
        q = p.PAD(f)
        q.SetAttribute(p.PAD_ATTRIB_NPTH)
        q.SetShape(p.PAD_SHAPE_CIRCLE)
        q.SetSize(p.VECTOR2I(nm(1.152), nm(1.152)))
        q.SetDrillSize(p.VECTOR2I(nm(1.152), nm(1.152)))
        q.SetLayerSet(p.PAD.UnplatedHoleMask())
        q.SetLocalSolderMaskMargin(nm(.148))
        f.Add(q)
        f.SetPosition(at(x, y))
        b.Add(f)
    edge = p.PCB_SHAPE(b, p.SHAPE_T_RECT)
    edge.SetStart(at(0, 0))
    edge.SetEnd(at(*SIZE))
    edge.SetLayer(p.Edge_Cuts)
    edge.SetWidth(nm(.1))
    b.Add(edge)

    def track(a, c, width, layer=p.F_Cu):
        t = p.PCB_TRACK(b)
        t.SetStart(a)
        t.SetEnd(c)
        t.SetWidth(nm(width))
        t.SetLayer(layer)
        t.SetNet(short["VCC"])
        b.Add(t)

    plug, c3 = pads["J1", "1"], pads["C3", "1"]
    track(plug, at(*DOWN), WIDTH)
    track(at(*DOWN), at(*UP), WIDTH, p.B_Cu)
    for q in (DOWN, UP):
        v = p.PCB_VIA(b)
        v.SetPosition(at(*q))
        v.SetWidth(nm(.6))
        v.SetDrill(nm(.3))
        v.SetNet(short["VCC"])
        b.Add(v)
    corner = p.VECTOR2I(c3.x, at(*UP).y)
    track(at(*UP), corner, WIDTH)
    track(corner, c3, WIDTH)
    for layer in (p.F_Cu, p.In1_Cu, p.B_Cu):
        z = p.ZONE(b)
        z.SetLayer(layer)
        z.SetNet(short["GND"])
        z.SetLocalClearance(nm(.2))
        z.SetMinThickness(nm(.2))
        z.SetIslandRemovalMode(p.ISLAND_REMOVAL_MODE_ALWAYS)
        o = z.Outline()
        o.NewOutline()
        for x, y in ((.5, .5), (SIZE[0] - .5, .5), (SIZE[0] - .5, SIZE[1] - .5), (.5, SIZE[1] - .5)):
            o.Append(at(x, y))
        b.Add(z)
    b.BuildConnectivity()
    p.ZONE_FILLER(b).Fill(b.Zones())
    p.SaveBoard(out, b)
    print("made")


if __name__ == "__main__":
    draw(*sys.argv[1:])
