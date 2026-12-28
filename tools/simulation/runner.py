"""Run every simulation corner in an isolated worker process and judge measurements.

Each corner's netlist, raw vectors, ngspice messages and measurement values are
retained in the output directory with hashes. A simulation result never claims
more than its models: authored and assumption-based models are reported as such.
"""
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from . import measure as m
from .netlist import build, ID

ROOT = Path(__file__).resolve().parents[2]
ANALYSIS_KEYS = {
    "op": set(),
    "ac": {"points_per_decade", "start_hz", "stop_hz"},
    "tran": {"step_s", "stop_s"},
    "noise": {"output", "input_source", "points_per_decade", "start_hz", "stop_hz"},
}
LIMITS = {"corners": 32, "analyses": 12, "measures": 200}


def number(value, name, *, positive=True):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or (
            positive and value <= 0):
        raise ValueError(f"{name} must be a finite positive number")
    return float(value)


def command(analysis, nodes, fixtures):
    kind = analysis.get("type")
    if kind not in ANALYSIS_KEYS or set(analysis) - {"id", "type"} != ANALYSIS_KEYS[kind]:
        raise ValueError(f"Analysis {analysis.get('id')!r}: type must be op/ac/tran/noise with exactly "
                         f"the fields {sorted(ANALYSIS_KEYS.get(kind, ()))}")
    if kind == "op":
        return "op"
    if kind == "tran":
        step, stop = number(analysis["step_s"], "step_s"), number(analysis["stop_s"], "stop_s")
        if stop / step > 2_000_000:
            raise ValueError("Transient analysis requests too many points")
        return f"tran {step!r} {stop!r}"
    points = analysis["points_per_decade"]
    if type(points) is not int or not 1 <= points <= 1000:
        raise ValueError("points_per_decade must be an integer 1..1000")
    start, stop = number(analysis["start_hz"], "start_hz"), number(analysis["stop_hz"], "stop_hz")
    if start >= stop:
        raise ValueError("start_hz must be below stop_hz")
    if kind == "ac":
        return f"ac dec {points} {start!r} {stop!r}"
    output = analysis["output"]
    terms = m.signal_vectors(output, nodes, {})
    if not terms or any(not name.startswith("v(") for name, _ in terms):
        raise ValueError("Noise output must be a voltage signal")
    pos = nodes[output["voltage"]]
    ref = nodes.get(output.get("reference")) if output.get("reference") else None
    source = analysis["input_source"]
    if source not in fixtures:
        raise ValueError("Noise input_source must be a fixture voltage/current source id")
    target = f"v({pos},{ref})" if ref and ref != "0" else f"v({pos})"
    return f"noise {target} {source.lower()} dec {points} {start!r} {stop!r}"


def validate_spec(spec):
    if not isinstance(spec, dict):
        raise ValueError("simulation must be an object")
    allowed = {"ground_net", "compatibility", "parameters", "models", "elements", "not_simulated", "fixtures",
               "corners", "analyses", "measures"}
    if set(spec) - allowed:
        raise ValueError(f"Unknown simulation fields: {sorted(set(spec) - allowed)}")
    for key, limit in LIMITS.items():
        if not isinstance(spec.get(key), list) or not 1 <= len(spec[key]) <= limit:
            raise ValueError(f"simulation.{key} needs 1..{limit} entries")
    names = [c.get("name") for c in spec["corners"]]
    if len(set(names)) != len(names) or not all(isinstance(n, str) and ID.fullmatch(n) for n in names):
        raise ValueError("Corner names must be unique identifiers")
    for corner in spec["corners"]:
        if set(corner) - {"name", "parameters", "temperature_c", "description"}:
            raise ValueError(f"Corner {corner['name']}: unknown fields")
    ids = [a.get("id") for a in spec["analyses"]]
    if len(set(ids)) != len(ids) or not all(isinstance(i, str) and ID.fullmatch(i) for i in ids):
        raise ValueError("Analysis ids must be unique identifiers")
    measures = [x.get("id") for x in spec["measures"]]
    if len(set(measures)) != len(measures):
        raise ValueError("Measurement ids must be unique")
    for item in spec["measures"]:
        m.check_bounds(item)
        if item["analysis"] not in ids:
            raise ValueError(f"Measurement {item['id']} names unknown analysis {item['analysis']!r}")
        for corner in item.get("corners", []):
            if corner not in names:
                raise ValueError(f"Measurement {item['id']} names unknown corner {corner!r}")
    if spec.get("compatibility", "spice3") not in ("spice3", "ps", "lt", "kicad"):
        raise ValueError("compatibility must be spice3, ps, lt or kicad")


def worker_request(spec, netlist, coverage, measures):
    """List the vectors each analysis must retain for the requested measurements."""
    nodes = coverage["nodes"]
    instances = {ref: item["instance"] for ref, item in coverage["modelled"].items()}
    fixtures = {f["id"] for f in spec.get("fixtures", [])}
    analyses, saves = [], set()
    for analysis in spec["analyses"]:
        wanted = set()
        for item in measures:
            if item["analysis"] != analysis["id"] or analysis["type"] == "noise":
                continue
            for key in ("signal", "relative_to"):
                if item.get(key):
                    wanted.update(name for name, _ in m.signal_vectors(item[key], nodes, instances))
        saves.update(name for name in wanted if name.startswith("@"))
        analyses.append({"id": analysis["id"], "type": analysis["type"],
                         "command": command(analysis, nodes, fixtures), "vectors": sorted(wanted)})
    if saves:
        netlist = netlist.replace("\n.end\n", "\n.save all " + " ".join(sorted(saves)) + "\n.end\n")
    return netlist, analyses


def instance_names(netlist, coverage):
    for ref, item in coverage["modelled"].items():
        prefix = None
        for line in netlist.splitlines():
            token = line.split()[0] if line.split() else ""
            if token[1:].lower() == ref.lower():
                prefix = token
                break
        if prefix is None:
            raise ValueError(f"Could not find the simulated instance for {ref}")
        item["instance"] = prefix


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(circuit, spec, output, *, sources=None, timeout=300):
    """Simulate all corners; return a JSON-serialisable summary with pass/fail."""
    validate_spec(spec)
    output = Path(output)
    output.mkdir(parents=True)
    summary = {"engine": None, "date": date.today().isoformat(), "corners": {}, "measures": {}, "warnings": [], "coverage": None}
    data = {}
    for corner in spec["corners"]:
        netlist, coverage = build(circuit, spec, corner, sources=sources)
        instance_names(netlist, coverage)
        netlist, analyses = worker_request(spec, netlist, coverage, spec["measures"])
        cir = output / f"{corner['name']}.cir"
        request = output / f"{corner['name']}.request.json"
        result = output / f"{corner['name']}.vectors.json"
        cir.write_bytes(netlist.encode("ascii"))
        request.write_text(json.dumps({"netlist": cir.name, "analyses": analyses,
                                       "compatibility": spec.get("compatibility", "spice3")}, indent=2),
                           encoding="utf-8")
        process = subprocess.run([sys.executable, "-m", "tools.simulation", "worker", str(request), str(result)],
                                 cwd=ROOT, capture_output=True, text=True, timeout=timeout)
        (output / f"{corner['name']}.log.txt").write_text(process.stdout + process.stderr, encoding="utf-8")
        record = {"netlist_sha256": sha(netlist.encode("ascii")), "exit_code": process.returncode}
        if process.returncode or not result.is_file():
            record["error"] = (process.stderr.strip().splitlines() or ["worker failed"])[-1][:500]
            summary["corners"][corner["name"]] = record
            continue
        retained = json.loads(result.read_text(encoding="utf-8"))
        record["vectors_sha256"] = sha(result.read_bytes())
        summary["engine"] = retained["engine"]
        summary["corners"][corner["name"]] = record
        summary["coverage"] = {"modelled": sorted(coverage["modelled"]), "excluded": coverage["excluded"],
                               "models": coverage["models"]}
        for analysis in retained["analyses"]:
            for name, values in analysis["vectors"].items():
                analysis["vectors"][name] = [complex(*v) if isinstance(v, list) else v for v in values]
        data[corner["name"]] = ({a["id"]: a for a in retained["analyses"]}, coverage)
    failed_corners = sorted(name for name, record in summary["corners"].items() if "error" in record)
    for item in spec["measures"]:
        corners = item.get("corners") or [c["name"] for c in spec["corners"]]
        values, errors = {}, {}
        for corner in corners:
            if corner not in data:
                errors[corner] = "corner simulation failed"
                continue
            analyses, coverage = data[corner]
            instances = {ref: x["instance"] for ref, x in coverage["modelled"].items()}
            try:
                value = m.evaluate(item, analyses[item["analysis"]], coverage["nodes"], instances)
                if not math.isfinite(value):
                    raise ValueError("non-finite result")
                values[corner] = value
            except (ValueError, KeyError, ZeroDivisionError) as exc:
                errors[corner] = str(exc)
        passed = not errors and all(m.within(item, v) for v in values.values())
        summary["measures"][item["id"]] = {
            "requirement": item["requirement"], "unit": item["unit"],
            "bounds": {k: item[k] for k in ("min", "max") if k in item},
            "values": {k: float(f"{v:.12g}") for k, v in values.items()}, "errors": errors, "passed": passed}
    authored = sorted(name for name, basis in (summary["coverage"] or {}).get("models", {}).items()
                      if basis["origin"] != "vendor_evidence")
    if authored:
        summary["warnings"].append("Results depend on authored (non-vendor) models: " + ", ".join(authored))
    summary["failed_corners"] = failed_corners
    summary["failed_measures"] = sorted(k for k, v in summary["measures"].items() if not v["passed"])
    summary["passed"] = not failed_corners and not summary["failed_measures"]
    (output / "results.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary


def worker(request_path, result_path):
    """Executed in a fresh process: load one netlist, run whitelisted analyses."""
    from .ngspice import Spice
    from .netlist import BEHAVIOR
    request_path = Path(request_path)
    request = json.loads(request_path.read_text(encoding="utf-8"))
    netlist = (request_path.parent / request["netlist"]).read_text(encoding="ascii")
    spice = Spice()
    behavior = BEHAVIOR[request["compatibility"]]
    if behavior:
        spice.command(f"set ngbehavior={behavior}")
    spice.circuit(netlist)
    results = []
    for analysis in request["analyses"]:
        if not re.fullmatch(r"(op|ac|tran|noise) [A-Za-z0-9_ .,()+-]*|op", analysis["command"]):
            raise ValueError("Refusing non-whitelisted analysis command")
        spice.command(analysis["command"])
        plot = spice.plot()
        vectors = {}
        if analysis["type"] == "noise":
            index = int(re.fullmatch(r"noise(\d+)", plot).group(1))
            vectors["onoise_total"] = spice.vector(f"{plot}.onoise_total")
            vectors["inoise_total"] = spice.vector(f"{plot}.inoise_total")
            vectors["onoise_spectrum"] = spice.vector(f"noise{index - 1}.onoise_spectrum")
            x = spice.vector(f"noise{index - 1}.frequency")
        else:
            for name in analysis["vectors"]:
                vectors[name] = spice.vector(f"{plot}.{name}")
            x = None if analysis["type"] == "op" else spice.vector(
                f"{plot}." + ("time" if analysis["type"] == "tran" else "frequency"))
        if x is not None:
            x = [v.real if isinstance(v, complex) else v for v in x]
        encoded = {k: [[v.real, v.imag] if isinstance(v, complex) else v for v in values]
                   for k, values in vectors.items()}
        results.append({"id": analysis["id"], "type": analysis["type"], "plot": plot, "x": x,
                        "vectors": encoded})
    Path(result_path).write_text(json.dumps({"engine": spice.version, "analyses": results}), encoding="utf-8")
