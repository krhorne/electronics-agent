"""Placed, ruled, unrouted multilayer board from an approved hierarchical v2 schematic revision.

Gates: the source revision's authorization.json must record pcb_authorized = true, and its native schematic
must be unchanged since verification. Produces native/<name>.kicad_pcb with a project file carrying net classes
and design rules, a custom-rule file, zones and rule areas, then runs real KiCad DRC (with schematic parity and
zone refill) and the independent checks in layout_verify. Routing is left to a person; this is not a
manufacturing release.

    python -m tools.pcb.layout <source_revision> <layout_spec.json> <new_output_dir>
"""
from collections import Counter
import json
from pathlib import Path
import shutil
import sys

from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import command, fingerprint
from tools.schematic.library import Library
from tools.synthesis.hierarchy import partition, compare
from .hierarchy_trial import prepare, unchanged
from .layout_verify import verify_layout

TEMPLATE = Path(__file__).with_name("project-template.kicad_pro")       # settings as KiCad 10 writes them, without nets or classes of any project
NETCLASS_KEYS = ("bus_width", "diff_pair_gap", "diff_pair_via_gap", "diff_pair_width", "line_style",
                 "microvia_diameter", "microvia_drill", "pcb_color", "schematic_color", "tuning_profile", "wire_width")


def project_file(spec, name):
    pro = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    template_class = pro["net_settings"]["classes"][0]
    classes, patterns = [], []
    for priority, nc in enumerate(spec["netclasses"]):
        row = {k: template_class[k] for k in NETCLASS_KEYS}
        row.update({"name": nc["name"], "clearance": nc["clearance"], "track_width": nc["track_width"],
                    "via_diameter": nc["via_diameter"], "via_drill": nc["via_drill"],
                    "priority": 2147483647 if nc["name"] == "Default" else priority})
        classes.append(row)
        patterns += [{"netclass": nc["name"], "pattern": net} for net in nc.get("nets", [])]
    pro["net_settings"]["classes"] = classes
    pro["net_settings"]["netclass_patterns"] = patterns
    pro["net_settings"]["netclass_assignments"] = None
    rules = pro["board"]["design_settings"]["rules"]
    rules.update({k: v for k, v in spec["rules"].items() if k in rules})
    ds = pro["board"]["design_settings"]
    ds.pop("rule_severities", None)  # KiCad defaults: nothing silenced
    ds["drc_exclusions"] = []
    ds["track_widths"] = [0.0] + sorted({nc["track_width"] for nc in spec["netclasses"]})
    ds["via_dimensions"] = [{"diameter": 0.0, "drill": 0.0},
                            {"diameter": spec["rules"]["min_via_diameter"],
                             "drill": spec["rules"]["min_through_hole_diameter"]}]
    pro["meta"]["filename"] = name + ".kicad_pro"
    for key in ("boards", "sheets", "text_variables"):
        pro[key] = [] if isinstance(pro.get(key), list) else {}
    pro["libraries"] = {"pinned_footprint_libs": [], "pinned_symbol_libs": []}
    return pro


def footprint_dir(fpid, roots):
    lib, fname = fpid.split(":")
    for root in roots:
        if (Path(root) / (lib + ".pretty") / (fname + ".kicad_mod")).is_file():
            return str(root)
    raise ValueError(f"Footprint {fpid} not found in {roots}")


def generate(source_revision, spec_path, output, log="logs/pcb-layout.jsonl"):
    source, output = Path(source_revision).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError("New layout revision directory required")
    auth = json.loads((source / "authorization.json").read_text())
    if auth.get("pcb_authorized") is not True:
        raise ValueError("Source revision is not authorized for PCB layout")
    manifest = json.loads((source / "native/generation.json").read_text())
    unchanged(source, manifest)
    gui = source / "validation/gui-confirmation.json"
    gui_status = json.loads(gui.read_text())["gui_compatibility"] if gui.is_file() else "pending user GUI check"
    spec = json.loads(Path(spec_path).read_text())
    tool = KiCad(log=log)
    host.require(tool, "PCB layout")
    base = host.share(tool.executable)
    roots = [source / "source/footprints", base / "footprints"]
    roots = [r for r in roots if r.is_dir()]
    circuit = json.loads((source / "source/circuit.json").read_text())
    sheets = json.loads((source / "source/sheets.json").read_text())
    # Optional (default off): rails fed through a series R/L/ferrite/diode from a driven power net, as the
    # schematic generator accepts with derived_power=True (tools/synthesis/model.py DERIVED_SERIES).
    model, _ = partition(circuit, sheets, Library(source / "source/libraries", [base / "symbols"]),
                         roots if len(roots) > 1 else roots[0], derived_power=bool(spec.get("derived_power", False)),
                         max_sheets=spec.get("max_sheets", 32), capacity=spec.get("capacity", 256))   # larger designs: opt-in, as in the schematic generator
    plan = prepare(circuit, source / "validation/netlist.xml", manifest, model, base / "footprints")
    for c in plan["components"]:
        c["footprint_dir"] = footprint_dir(c["footprint"], roots)
    if set(spec["placements"]) != {c["reference"] for c in plan["components"]}:
        raise ValueError("Placements must cover exactly the schematic footprints")
    for hole in spec["mounting_holes"]:
        hole["footprint_dir"] = footprint_dir(hole["footprint"], roots)
    output.mkdir(parents=True)
    native, validation = output / "native", output / "validation"
    native.mkdir()
    validation.mkdir()
    shutil.copytree(source / "source/libraries", output / "source/libraries")
    if (source / "source/footprints").is_dir():
        shutil.copytree(source / "source/footprints", output / "source/footprints")
    for path in (source / "native").iterdir():
        if path.suffix == ".kicad_sch" or path.name == "sym-lib-table":
            shutil.copy2(path, native / path.name)
    name = spec["name"]
    tool.netlist(native / f"{name}.kicad_sch", validation / "netlist.xml")
    compare(circuit, model, validation / "netlist.xml", manifest)
    (output / "plan-input.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    (output / "layout-spec.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
    libs = sorted({c["footprint"].split(":")[0] for c in plan["components"]} |
                  {h["footprint"].split(":")[0] for h in spec["mounting_holes"]})
    entries = []
    for lib in libs:
        if (source / "source/footprints" / (lib + ".pretty")).is_dir():
            uri = "${KIPRJMOD}/../source/footprints/" + lib + ".pretty"
        else:
            uri = str(base / "footprints" / (lib + ".pretty")).replace("\\", "/")
        entries.append(f'  (lib (name "{lib}") (type "KiCad") (uri "{uri}") (options "") (descr ""))')
    (native / "fp-lib-table").write_text("(fp_lib_table\n  (version 7)\n" + "\n".join(entries) + "\n)\n",
                                         encoding="utf-8")
    board = native / f"{name}.kicad_pcb"
    worker = command([host.python(tool.executable), Path(__file__).with_name("layout_worker.py"),
                      output / "plan-input.json", output / "layout-spec.json", board, validation / "native.json"],
                     log, timeout=600)
    if worker.returncode:
        raise RuntimeError("Native layout worker failed: " + worker.stderr[-3000:])
    # The project file and custom rules are written after the worker so they are exactly ours.
    (native / f"{name}.kicad_pro").write_text(json.dumps(project_file(spec, name), indent=2), encoding="utf-8")
    (native / f"{name}.kicad_dru").write_text(spec["custom_rules"], encoding="utf-8")
    native_report = json.loads((validation / "native.json").read_text())
    independent = verify_layout(board, validation / "netlist.xml", spec, native_report)
    (validation / "independent.json").write_text(json.dumps(independent, indent=2), encoding="utf-8")
    drc = command([tool.executable, "pcb", "drc", "--schematic-parity", "--severity-all", "--refill-zones",
                   "--format", "json", "--output", validation / "drc.json", board], log, timeout=600)
    if drc.returncode not in (0, 5):
        raise RuntimeError("DRC execution failed: " + drc.stderr[-2000:])
    report = json.loads((validation / "drc.json").read_text(encoding="utf-8-sig"))
    by_type = Counter(v["type"] for v in report["violations"])
    classification = {"exit_code": drc.returncode, "violations_by_type": dict(by_type),
                      "violations": report["violations"], "schematic_parity": report["schematic_parity"],
                      "unconnected_items_expected_unrouted": len(report["unconnected_items"]),
                      "ignored_checks": report.get("ignored_checks", [])}
    (validation / "drc-classification.json").write_text(json.dumps(classification, indent=2), encoding="utf-8")
    unchanged(source, manifest)
    summary = {"layout": "placed, ruled, unrouted; routing by a person", "native_board": fingerprint(board),
               "source_revision": str(source), "gui_confirmation": gui_status,
               "components": independent["component_count"], "mounting_holes": independent["mounting_holes"],
               "pad_endpoints": independent["pad_endpoints"], "copper_layers": native_report["copper_layers"],
               "independent": {k: independent[k] for k in ("passed", "problems", "min_primary_island_copper_mm",
                                                            "closest_pair", "barrier_package_internal_mm")},
               "drc": {"violations_by_type": dict(by_type), "schematic_parity": len(report["schematic_parity"]),
                       "unconnected_items_expected_unrouted": len(report["unconnected_items"])},
               "zones": native_report["zones"], "manufacturing_ready": False, "routed": False}
    silk = native_report.get("silkscreen")
    if silk:
        summary["silkscreen"] = {"designators_placed": len(silk["placed"]), "hidden_on_silk": silk["hidden_on_silk"],
                                 "heights_mm": dict(Counter(v["height_mm"] for v in silk["placed"].values()))}
    (validation / "report.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


if __name__ == "__main__":
    result = generate(*sys.argv[1:4])
    print(json.dumps(result, indent=1)[:4000])
