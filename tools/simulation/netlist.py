"""Derive a SPICE netlist from the schema-v2 circuit and a simulation specification.

Connectivity is never authored separately: every circuit element's nodes come
from the circuit's own net assignments (the same data that is rendered to KiCad
and independently checked against KiCad's exported netlist). The simulation
specification only supplies element models, test fixtures, corners and
measurements. Every physical component must be modelled or explicitly excluded
with a reason.

Model-authored SPICE text is restricted to element lines and the .model,
.subckt/.ends, .param and .func directives. Control blocks, includes and every
other directive are rejected, so simulation text cannot run commands or read
files. Vendor model text is taken only from hash-checked evidence snapshots.
"""
import math
import re

ELEMENT = re.compile(r"[RCLKDQJMVIEFGHBXSWTZ]", re.IGNORECASE)
DIRECTIVES = (".model", ".subckt", ".ends", ".param", ".func")
PASSIVE = re.compile(r"Device:(R|C|CP|C_Polarized|L)(_[A-Za-z0-9_]+)?")
PLACEHOLDER = re.compile(r"\{(ref|pin|p|net):?([^{}]*)\}")
ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,31}")
SCALE = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3,
         "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
BEHAVIOR = {"spice3": None, "ps": "psa", "lt": "ltpsa", "kicad": "kicad"}


def parse_value(text):
    """Parse a KiCad component value such as 1k, 4k7, 4.7u, 100nF, 2R2 or 1M (mega).

    Returns None when the value is not a plain engineering number, in which case
    the specification must supply an explicit element template.
    """
    match = re.match(r"\s*(\d+(?:\.\d+)?)\s?([fpnuµμmkKMGTR]?)(\d*)(?:ohms?|Ohms?|Ω|F|H)?(?=\s|$|[,;/])",
                     str(text))
    if not match:
        return None
    whole, suffix, fraction = match.groups()
    if fraction and ("." in whole or not suffix):
        return None
    number = float(whole + ("." + fraction if fraction else ""))
    if suffix in ("", "R"):
        return number
    return number * SCALE[suffix]


def fmt(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError(f"Simulation parameter must be a finite number: {value!r}")
    return repr(float(value))


def ground_names(spec):
    names = spec.get("ground_net")
    if not isinstance(names, str):
        raise ValueError("simulation.ground_net must name the circuit's reference net")
    return names


def nodes(circuit, spec):
    ground = ground_names(spec)
    names = {net["name"] for net in circuit["nets"]}
    if ground not in names:
        raise ValueError(f"simulation.ground_net {ground!r} is not a circuit net")
    mapping, used = {}, set()
    for name in sorted(names):
        if name == ground:
            mapping[name] = "0"
            continue
        base = "n_" + re.sub(r"[^a-z0-9_]", "_", name.lower().replace("+", "p").replace("-", "m"))
        node, index = base, 2
        while node in used:
            node, index = f"{base}_{index}", index + 1
        used.add(node)
        mapping[name] = node
    return mapping


def safe_lines(text, where, *, allow_directives):
    lines = []
    for raw in str(text).splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        lower = line.lower()
        if line.startswith("+"):
            ok = True
        elif line.startswith("."):
            ok = allow_directives and lower.split()[0] in DIRECTIVES
        else:
            ok = bool(ELEMENT.match(line))
        if not ok or any(token in lower for token in (".control", ".endc", ".include", ".lib ", "shell")):
            raise ValueError(f"{where}: unsupported or unsafe SPICE line: {line[:80]!r}")
        if not line.isascii():
            raise ValueError(f"{where}: SPICE text must be ASCII")
        lines.append(line)
    return lines


def parameters(spec, corner):
    values = dict(spec.get("parameters", {}))
    for key, value in corner.get("parameters", {}).items():
        if key not in values:
            raise ValueError(f"Corner {corner['name']!r} sets undeclared parameter {key!r}")
        values[key] = value
    for key, value in values.items():
        if not ID.fullmatch(key):
            raise ValueError(f"Invalid parameter name {key!r}")
        fmt(value)
    return values


def substitute(template, where, *, ref=None, pins=None, params, node_map):
    def replace(match):
        kind, arg = match.groups()
        if kind == "ref":
            if ref is None or arg:
                raise ValueError(f"{where}: {{ref}} is only valid in element templates")
            return ref
        if kind == "pin":
            if pins is None or arg not in pins:
                raise ValueError(f"{where}: unknown pin {arg!r}")
            used.add(arg)
            return pins[arg]
        if kind == "p":
            if arg not in params:
                raise ValueError(f"{where}: undeclared parameter {arg!r}")
            return fmt(params[arg])
        if arg not in node_map:
            raise ValueError(f"{where}: unknown circuit net {arg!r}")
        return node_map[arg]
    used = set()
    text = PLACEHOLDER.sub(replace, template)
    if "{" in text or "}" in text:
        raise ValueError(f"{where}: malformed placeholder")
    return text, used


def model_text(model, sources):
    """Return sanitised model text and its recorded basis."""
    if not isinstance(model, dict) or not ID.fullmatch(str(model.get("name", ""))):
        raise ValueError("Each simulation model requires a name")
    if not str(model.get("basis", "")).strip():
        raise ValueError(f"Model {model['name']}: state its basis (vendor evidence, derivation or assumption)")
    if model.get("source_file"):
        if model.get("text"):
            raise ValueError(f"Model {model['name']}: use source_file or text, not both")
        source = sources.get(model["source_file"])
        if source is None:
            raise ValueError(f"Model {model['name']}: source_file must be a snapshotted evidence file")
        return safe_lines(source, f"model {model['name']}", allow_directives=True), "vendor_evidence"
    return safe_lines(model.get("text", ""), f"model {model['name']}", allow_directives=True), "authored"


def build(circuit, spec, corner, *, sources=None):
    """Return (netlist_text, coverage) for one corner.

    The circuit must already have passed tools.synthesis.model.validate, so its
    pin mappings match the installed symbols. sources maps snapshot path -> text
    for vendor model files.
    """
    sources = sources or {}
    node_map = nodes(circuit, spec)
    params = parameters(spec, corner)
    elements = spec.get("elements", {})
    excluded = spec.get("not_simulated", {})
    physical = [c for c in circuit["components"] if not c["reference"].startswith("#")]
    references = {c["reference"] for c in physical}
    unknown = (set(elements) | set(excluded)) - references
    if unknown:
        raise ValueError(f"Simulation names unknown components: {sorted(unknown)}")
    overlap = set(elements) & set(excluded)
    if overlap:
        raise ValueError(f"Components both simulated and excluded: {sorted(overlap)}")
    lines = [f"* {circuit['name']} corner {corner['name']} (generated from circuit.json)"]
    coverage = {"modelled": {}, "excluded": {}, "nodes": node_map}
    for component in physical:
        ref = component["reference"]
        pins = {}
        for number, mapping in component["pins"].items():
            pins[number] = node_map[mapping] if isinstance(mapping, str) else f"nc_{ref.lower()}_{number}"
        if ref in excluded:
            if not str(excluded[ref]).strip():
                raise ValueError(f"{ref}: state why it is not simulated")
            coverage["excluded"][ref] = excluded[ref]
            continue
        element = elements.get(ref)
        if element is None:
            value = parse_value(component["value"])
            match = PASSIVE.fullmatch(component["symbol"])
            if not match or value is None or len(pins) != 2:
                raise ValueError(f"{ref} ({component['symbol']}, {component['value']!r}) needs an explicit "
                                 "simulation element template or a not_simulated reason")
            letter = "C" if match.group(1).startswith("C") else match.group(1)
            first, second = sorted(pins, key=lambda p: (len(p), p))
            lines.append(f"{letter}{ref} {pins[first]} {pins[second]} {fmt(value)}")
            coverage["modelled"][ref] = {"method": "value_from_circuit", "value": value}
            continue
        if not isinstance(element, dict) or not isinstance(element.get("template"), str):
            raise ValueError(f"{ref}: element requires a template string")
        text, used = substitute(element["template"], ref, ref=ref, pins=pins, params=params, node_map=node_map)
        element_lines = safe_lines(text, ref, allow_directives=False)
        if len(element_lines) != 1:
            raise ValueError(f"{ref}: template must produce one element line")
        if not element_lines[0][1:].lower().startswith(ref.lower()):
            raise ValueError(f"{ref}: template must start with the element letter followed by {{ref}}")
        connected = {p for p, m in component["pins"].items() if isinstance(m, str)}
        unmodelled = element.get("unmodelled_pins", {})
        missing = connected - used - set(unmodelled)
        if missing:
            raise ValueError(f"{ref}: connected pins {sorted(missing)} are neither modelled nor justified "
                             "in unmodelled_pins")
        if any(not str(reason).strip() for reason in unmodelled.values()) or set(unmodelled) - set(pins):
            raise ValueError(f"{ref}: unmodelled_pins needs a reason for each real pin")
        lines.append(element_lines[0])
        coverage["modelled"][ref] = {"method": "template", "pins_used": sorted(used),
                                     "unmodelled_pins": unmodelled}
    fixture_ids = set()
    for fixture in spec.get("fixtures", []):
        fid = fixture.get("id", "")
        if not ID.fullmatch(fid) or fid in fixture_ids or fid.lower() in {r.lower() for r in references}:
            raise ValueError(f"Invalid or duplicate fixture id {fid!r}")
        if not str(fixture.get("purpose", "")).strip():
            raise ValueError(f"Fixture {fid}: state its purpose (source, load, stimulus)")
        fixture_ids.add(fid)
        text, _ = substitute(fixture.get("line", ""), f"fixture {fid}", params=params, node_map=node_map)
        fixture_lines = safe_lines(text, f"fixture {fid}", allow_directives=False)
        if len(fixture_lines) != 1 or not fixture_lines[0].lower().startswith(fid.lower()):
            raise ValueError(f"Fixture {fid}: line must be one element named exactly {fid}")
        lines.append(fixture_lines[0])
    bases = {}
    for model in spec.get("models", []):
        model_lines, origin = model_text(model, sources)
        bases[model["name"]] = {"origin": origin, "basis": model["basis"],
                                "source_file": model.get("source_file")}
        lines.extend(model_lines)
    coverage["models"] = bases
    temperature = corner.get("temperature_c", 27)
    lines.append(f".options temp={fmt(temperature)} tnom=27")
    lines.append(".end")
    return "\n".join(lines) + "\n", coverage
