"""Check a hand-routed board produced from a tools.pcb.layout revision, without modifying it.

    python -m tools.pcb.check_routed <layout_revision_dir> <new_report_dir>

Runs real KiCad DRC (schematic parity, all severities; zones are refilled in memory only, the board file is not
saved) and the independent checks of layout_verify in routed mode: schematic identity and pad nets, mounting
holes, zones and keepouts on every copper layer, and the isolation barrier including track and via copper.
Acceptance for fabrication review: no DRC violations, no unconnected items, no parity findings, independent
checks passed, and the supply-pin check too if the layout spec has "decoupling_check". This is a check, not a manufacturing approval.
"""
from collections import Counter
import json
from pathlib import Path
import sys

from tools.kicad_cli import KiCad
from tools.kicad_cli.runner import command, fingerprint
from .layout_verify import verify_layout


def check(revision, out, log="logs/pcb-layout.jsonl"):
    revision, out = Path(revision).resolve(), Path(out).resolve()
    if out.exists():
        raise ValueError("New report directory required")
    spec = json.loads((revision / "layout-spec.json").read_text())
    board = revision / "native" / f"{spec['name']}.kicad_pcb"
    before = fingerprint(board)
    out.mkdir(parents=True)
    tool = KiCad(log=log)
    drc = command([tool.executable, "pcb", "drc", "--schematic-parity", "--severity-all", "--refill-zones",
                   "--format", "json", "--output", out / "drc.json", board], log, timeout=600)
    if drc.returncode not in (0, 5):
        raise RuntimeError("DRC execution failed: " + drc.stderr[-2000:])
    if fingerprint(board)["sha256"] != before["sha256"]:
        raise RuntimeError("Board file changed during checking")
    report = json.loads((out / "drc.json").read_text(encoding="utf-8-sig"))
    independent = verify_layout(board, revision / "validation" / "netlist.xml", spec, routed=True)
    result = {"board": before, "drc_violations_by_type": dict(Counter(v["type"] for v in report["violations"])),
              "unconnected_items": len(report["unconnected_items"]), "schematic_parity": len(report["schematic_parity"]),
              "independent": independent}
    decoupling_ok = True
    if "decoupling_check" in spec:  # opt-in: supply pin to capacitor along the copper (tools/pcb/decoupling.py)
        from .decoupling import check as decoupling_check, table
        dec = decoupling_check(board, revision / "validation" / "netlist.xml", spec)
        (out / "decoupling.json").write_text(json.dumps(dec, indent=1, default=list), encoding="utf-8")
        (out / "decoupling.md").write_text(table(dec) + "\n", encoding="utf-8")
        result["decoupling"] = {k: dec[k] for k in ("passed", "counts", "problems")}
        decoupling_ok = dec["passed"]
    result["accepted_for_fabrication_review"] = (not report["violations"] and not report["unconnected_items"]
                                                 and not report["schematic_parity"] and independent["passed"]
                                                 and decoupling_ok)
    (out / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    r = check(sys.argv[1], sys.argv[2])
    print(json.dumps({k: v for k, v in r.items() if k != "independent"}, indent=1))
    print("independent:", r["independent"]["passed"], r["independent"]["problems"][:10],
          "min primary-island copper", r["independent"]["min_primary_island_copper_mm"], "mm")
