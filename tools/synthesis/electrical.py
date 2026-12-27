"""Electrical design-rule checks beyond KiCad ERC, run on a validated circuit model.

These are engineering-practice checks, not proofs of function:
- floating digital/analog inputs (an explicit no-connect on an input pin);
- supply pins without a local decoupling capacitor to a reference net;
- open-collector/open-drain nets without any resistor (pull-up) on the net.
Floating inputs block approval; the heuristic checks are warnings that the
reviewer must accept or resolve with datasheet evidence.
"""
import re

GROUND = re.compile(r"(?i)(^|[_-])(a|d|p|s|iso|sig|pwr)?(gnd|vss|ground|com)([_-]|\d|$)|^0$")
CAPACITOR = re.compile(r"Device:(C|CP|C_Polarized)(_[A-Za-z0-9_]+)?")
RESISTOR = re.compile(r"Device:R(_[A-Za-z0-9_]+)?")


def is_ground(net):
    return bool(GROUND.search(net))


def check(circuit, model):
    blockers, warnings = [], []
    components = {e["component"]["reference"]: e for e in model["entries"]}
    for ref, entry in components.items():
        if entry["virtual"]:
            continue
        for number, mapping in entry["component"]["pins"].items():
            pin = entry["symbol"]["pins"][number]
            if isinstance(mapping, dict) and pin["electrical_type"] == "input":
                blockers.append(f"{ref}.{number} ({pin['name'] or 'unnamed'}) is an input left unconnected; "
                                "tie it to a defined level per the datasheet (an unused CMOS/op-amp input "
                                "must not float)")
            elif isinstance(mapping, dict) and pin["electrical_type"] in ("bidirectional", "tri_state"):
                warnings.append(f"{ref}.{number} ({pin['name'] or 'unnamed'}) {pin['electrical_type']} pin is "
                                "unconnected; confirm the datasheet permits it to float")
    endpoints = model["endpoints"]
    capacitors = {}
    for ref, entry in components.items():
        if CAPACITOR.fullmatch(entry["component"]["symbol"]):
            nets = [m for m in entry["component"]["pins"].values() if isinstance(m, str)]
            capacitors[ref] = set(nets)
    for ref, entry in components.items():
        if entry["virtual"]:
            continue
        supplies = {m for n, m in entry["component"]["pins"].items()
                    if isinstance(m, str) and entry["symbol"]["pins"][n]["electrical_type"] == "power_in"}
        rails = {net for net in supplies if not is_ground(net)}
        references = {net for net in supplies if is_ground(net)} or {
            net for net in model["nets"] if is_ground(net)}
        for rail in sorted(rails):
            if not any(rail in nets and nets & references for nets in capacitors.values()):
                warnings.append(f"{ref}: supply pin net {rail} has no capacitor to a reference net "
                                f"({', '.join(sorted(references)) or 'none identified'}); add local decoupling "
                                "per the datasheet or justify its absence")
    for net, members in endpoints.items():
        kinds = {t for _, _, t in members}
        if kinds & {"open_collector", "open_emitter"}:
            if not any(RESISTOR.fullmatch(components[r]["component"]["symbol"]) for r, _, _ in members):
                warnings.append(f"Net {net} has an open-collector/emitter pin but no resistor on the net; "
                                "confirm a pull-up/down exists (internal or external)")
    return {"blockers": blockers, "warnings": warnings}
