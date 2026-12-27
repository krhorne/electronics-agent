"""Validate circuit JSON against installed pins, then emit native KiCad files."""
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path
import re
from uuid import uuid4
import xml.etree.ElementTree as ET

from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import audit, discover, fingerprint
from .library import Library
from .sexpr import Atom, child, children, dumps, n

# KiCad tag 10.0.8: eeschema/sch_file_versions.h; also confirmed in installed demos.
SCHEMATIC_VERSION = 20260306


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate JSON key: {key}")
        obj[key] = value
    return obj


def load_spec(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_pairs,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"Invalid number: {value}")))


def _text(value, field):
    if not isinstance(value, str) or not value or any(ord(c) < 32 for c in value):
        raise ValueError(f"{field} must be a nonempty string without control characters")
    return value


def _keys(obj, required, optional, where):
    if not isinstance(obj, dict) or set(obj) - (set(required) | set(optional)) or set(required) - set(obj):
        raise ValueError(f"Malformed {where}; required={sorted(required)}, optional={sorted(optional)}")


def validate_spec(spec, library):
    _keys(spec, {"schema_version", "name", "components", "nets"},
          {"description", "supply_voltage_v", "notes"}, "specification")
    if type(spec["schema_version"]) is not int or spec["schema_version"] != 1:
        raise ValueError("schema_version must be integer 1")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", _text(spec["name"], "name")):
        raise ValueError("Invalid project name")
    if "supply_voltage_v" in spec and (type(spec["supply_voltage_v"]) not in (float, int)
            or not math.isfinite(spec["supply_voltage_v"]) or spec["supply_voltage_v"] <= 0):
        raise ValueError("supply_voltage_v must be positive and finite")
    if "description" in spec:
        _text(spec["description"], "description")
    if "notes" in spec:
        if not isinstance(spec["notes"], list):
            raise ValueError("notes must be an array of strings")
        for note in spec["notes"]:
            _text(note, "note")
    nets = spec["nets"]
    if not isinstance(nets, list) or not nets:
        raise ValueError("nets must be a nonempty array")
    for net in nets:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_+-]{0,31}", _text(net, "net")):
            raise ValueError(f"Invalid net name: {net}")
    if len(set(nets)) != len(nets):
        raise ValueError("Duplicate net names")
    components = spec["components"]
    if not isinstance(components, list) or not 1 <= len(components) <= 12:
        raise ValueError("components must be an array of 1..12 single-unit components")
    resolved, refs, endpoints, placed = [], set(), Counter(), []
    for index, comp in enumerate(components):
        _keys(comp, {"symbol", "reference", "value", "pins"}, {"at"}, "component")
        ref = _text(comp["reference"], "reference")
        if not re.fullmatch(r"[A-Za-z]+[1-9][0-9]*", ref) or ref.upper() in refs:
            raise ValueError(f"Invalid/duplicate reference: {ref}")
        refs.add(ref.upper())
        _text(comp["value"], "value")
        symbol = library.resolve(comp["symbol"])
        if children(symbol["definition"], "power"):
            raise ValueError(f"Power/virtual symbol instances are unsupported in Phase 2A: {ref}")
        pins = comp["pins"]
        if not isinstance(pins, dict) or not all(isinstance(k, str) for k in pins):
            raise ValueError(f"Pin assignments must be an object of pin-number strings: {ref}")
        invalid, missing = set(pins) - set(symbol["pins"]), set(symbol["pins"]) - set(pins)
        if invalid or missing:
            raise ValueError(f"Invalid pin numbers {sorted(invalid)}; missing connections {sorted(missing)}: {ref}")
        for number, net in pins.items():
            if not isinstance(net, str) or net not in nets:
                raise ValueError(f"Undeclared net for {ref}.{number}: {net!r}")
            if symbol["pins"][number]["hidden"]:
                raise ValueError(f"Hidden pins unsupported in Phase 2A: {ref}.{number}")
            endpoints[net] += 1
        at = comp.get("at", [50.8 + (index % 3) * 76.2, 50.8 + (index // 3) * 38.1])
        if not isinstance(at, list) or len(at) != 2 or any(type(v) not in (int, float)
                or not math.isfinite(v) or not 20 <= v <= limit
                for v, limit in zip(at, (270, 180))):
            raise ValueError(f"Invalid A4 component position: {ref}")
        if any(abs(at[0] - x) < 30 and abs(at[1] - y) < 20 for x, y in placed):
            raise ValueError(f"Component positions too close: {ref}")
        # All pin endpoints and stubs must fit within their allocated cell and on-grid.
        for pin in symbol["pins"].values():
            if abs(pin["x"]) > 20 or abs(pin["y"]) > 10 or pin["angle"] not in (0, 90, 180, 270):
                raise ValueError(f"Symbol geometry exceeds Phase 2A layout support: {ref}")
            for coordinate in (at[0] + pin["x"], at[1] - pin["y"]):
                if abs(coordinate / 1.27 - round(coordinate / 1.27)) > 1e-5:
                    raise ValueError(f"Pin endpoints must be on the 1.27 mm grid: {ref}")
        placed.append(at)
        resolved.append({"component": deepcopy(comp), "symbol": symbol, "at": at})
    isolated = [net for net in nets if endpoints[net] < 2]
    if isolated:
        raise ValueError(f"Missing connections: nets need at least two pins: {isolated}")
    return resolved


def _uuid():
    return n("uuid", str(uuid4()))


def _effects(size=1.27, hidden=False):
    result = n("effects", n("font", n("size", size, size)))
    if hidden:
        result.append(n("hide", Atom("yes")))
    return result


def render(spec, resolved, project_name):
    root_uuid = str(uuid4())
    root = n("kicad_sch", n("version", SCHEMATIC_VERSION), n("generator", "electronics_agent"),
             n("generator_version", "2A"), n("uuid", root_uuid), n("paper", "A4"),
             n("title_block", n("title", spec["name"]), n("rev", "Phase 2A")))
    used = {entry["symbol"]["library_id"]: entry["symbol"]["definition"] for entry in resolved}
    root.append(n("lib_symbols", *[deepcopy(used[key]) for key in sorted(used)]))
    connections, instances = [], []
    for entry in resolved:
        comp, lib, (x, y) = entry["component"], entry["symbol"], entry["at"]
        instance = n("symbol", n("lib_id", comp["symbol"]), n("at", x, y, 0), n("unit", 1), n("body_style", 1),
                     n("exclude_from_sim", Atom("no")), n("in_bom", Atom("yes")),
                     n("on_board", Atom("yes")), n("in_pos_files", Atom("yes")), n("dnp", Atom("no")), _uuid())
        vertical = all(pin["angle"] in (90, 270) for pin in lib["pins"].values())
        for key, value, dy, hidden in (("Reference", comp["reference"], -7.62, False),
                                      ("Value", comp["value"], 7.62, False),
                                      ("Footprint", "", 0, True), ("Datasheet", "", 0, True)):
            fx, fy = x + 2.54, y + dy
            effects = _effects()
            if vertical and not hidden:
                # Keep fields beside the body, clear of the top/bottom labelled stubs.
                fx, fy = x + 5.08, y + (-1.27 if key == "Reference" else 1.27)
                effects.append(n("justify", Atom("left")))
            prop = n("property", key, value, n("at", fx, fy, 0))
            if hidden:
                prop.append(n("hide", Atom("yes")))
            prop.extend([n("show_name", Atom("no")), n("do_not_autoplace", Atom("yes")), effects])
            instance.append(prop)
        instance.append(n("instances", n("project", project_name,
                            n("path", "/" + root_uuid, n("reference", comp["reference"]), n("unit", 1)))))
        for number, pin in lib["pins"].items():
            instance.append(n("pin", number, _uuid()))
            px, py = round(x + pin["x"], 6), round(y - pin["y"], 6)
            rad = math.radians(pin["angle"])
            ex, ey = round(px - 5.08 * math.cos(rad), 6), round(py + 5.08 * math.sin(rad), 6)
            connections.append(n("wire", n("pts", n("xy", px, py), n("xy", ex, ey)),
                                 n("stroke", n("width", 0), n("type", Atom("default"))), _uuid()))
            effects = _effects(1.0)
            effects.append(n("justify", Atom("left"), Atom("bottom")))
            connections.append(n("label", comp["pins"][number], n("at", ex, ey, 0), effects, _uuid()))
        instances.append(instance)
    root.extend(connections)
    root.extend(instances)
    root.append(n("sheet_instances", n("path", "/", n("page", "1"))))
    root.append(n("embedded_fonts", Atom("no")))
    return dumps(root) + "\n"


def generate(spec_path, output, *, library_root=None, log="logs/phase2a.jsonl", executable=None):
    event = {"type": "validation", "operation": "schematic_generate", "passed": False,
             "gui_compatibility": "pending_manual_open_confirmation"}
    try:
        tool = KiCad(executable, log=log)
        host.require(tool, "Phase 2A")
        spec_path, output = Path(spec_path).resolve(), Path(output).resolve()
        event.update(specification=fingerprint(spec_path), output=str(output))
        if output.exists() or output.suffix != ".kicad_sch" or output == Path(log).resolve():
            raise ValueError("Output must be a new .kicad_sch file distinct from audit log")
        spec = load_spec(spec_path)
        library = Library(library_root or host.share(tool.executable) / "symbols")
        resolved = validate_spec(spec, library)
        text = render(spec, resolved, output.stem)
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        manifest = {"specification": fingerprint(spec_path), "schematic": fingerprint(output),
                    "kicad_version": tool.version, "gui_compatibility": event["gui_compatibility"],
                    "symbols": [{"reference": e["component"]["reference"],
                                 "library_id": e["symbol"]["library_id"], "source": e["symbol"]["source"],
                                 "pins": e["symbol"]["pins"]} for e in resolved]}
        event.update(passed=True, manifest=manifest)
        return manifest
    except Exception as exc:
        event["error"] = str(exc)
        raise
    finally:
        audit(log, event)


def assert_connectivity(spec, netlist_path, *, log="logs/phase2a.jsonl", library=None):
    """Compare exported component identities, values and exact per-net pin membership."""
    event = {"type": "validation", "operation": "netlist_connectivity", "passed": False}
    try:
        library = library or Library(host.share(discover()) / "symbols")
        resolved = validate_spec(spec, library)
        expected_types = {(e["component"]["reference"], number): pin["electrical_type"]
                          for e in resolved for number, pin in e["symbol"]["pins"].items()}
        root = ET.parse(netlist_path).getroot()
        if root.tag != "export":
            raise ValueError("Not a KiCad XML netlist")
        expected_components = {c["reference"]: (c["value"], *c["symbol"].split(":")) for c in spec["components"]}
        actual_components = {}
        for comp in root.findall("components/comp"):
            ref, lib = comp.get("ref"), comp.find("libsource")
            if ref in actual_components or lib is None:
                raise ValueError("Duplicate component or missing libsource in exported netlist")
            actual_components[ref] = (comp.findtext("value"), lib.get("lib"), lib.get("part"))
        if expected_components != actual_components:
            raise ValueError(f"Exported component identity/value mismatch: expected {expected_components}, actual {actual_components}")
        # KiCad XML prefixes local root-sheet labels with '/'. Keep the prefix
        # explicit rather than stripping arbitrary hierarchy from exported names.
        expected = {"/" + net: set() for net in spec["nets"]}
        for comp in spec["components"]:
            for pin, net in comp["pins"].items():
                expected["/" + net].add((comp["reference"], pin))
        actual, seen = {}, set()
        for net in root.findall("nets/net"):
            name = net.get("name")
            if name in actual:
                raise ValueError(f"Duplicate exported net: {name}")
            members = set()
            for node in net.findall("node"):
                endpoint = (node.get("ref"), node.get("pin"))
                if endpoint in seen:
                    raise ValueError(f"Duplicate exported pin: {endpoint}")
                if endpoint in expected_types and node.get("pintype") != expected_types[endpoint]:
                    raise ValueError(f"Exported pin electrical type mismatch: {endpoint}")
                seen.add(endpoint)
                members.add(endpoint)
            actual[name] = members
        if expected != actual:
            raise ValueError(f"Exported component-pin connectivity mismatch: expected {expected}, actual {actual}")
        event.update(passed=True, netlist=fingerprint(Path(netlist_path)),
                     components=len(actual_components), pins=len(seen),
                     pin_electrical_types={f"{ref}.{pin}": kind for (ref, pin), kind in expected_types.items()},
                     nets={key: sorted(value) for key, value in actual.items()})
        return event
    except Exception as exc:
        event["error"] = str(exc)
        raise
    finally:
        audit(log, event)
