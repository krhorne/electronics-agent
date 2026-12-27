# Phase 3B native schematic synthesis

> A record of how this part was built and tested, step by step, on Windows with KiCad 10.0.8. The `logs/` files it names are not in this repository.

> The example project `phase3b_555` is not stored in this repository. `python -m tools.synthesis.demo` writes its circuit anew.

`tools.synthesis` adds a reusable schema-v2 schematic engine beside the preserved
schema-v1 Phase 2A/3A workflow. Codex authors the architecture and explicit circuit
specification. There is no topology whitelist or device-specific renderer. The
555 fixture contains values, net assignments and optional placements; the renderer
contains no NE555/LED reference-name or pin-number layout special cases.

## Commands

```powershell
python -m tools.record_command -- python -m tools.planning.capabilities projects/phase3b_555/circuit.json
python -m tools.record_command -- python -m tools.synthesis generate projects/phase3b_555/circuit.json --output build/new_555/phase3b_555.kicad_sch
python -m tools.record_command -- python -m tools.synthesis verify projects/phase3b_555/circuit.json build/new_555/phase3b_555.kicad_sch --output-dir build/new_555/validation
$env:KICAD_INTEGRATION='1'
python -m tools.record_command -- python -m unittest discover -s tests -v
```

Outputs must be new paths. Failed input/layout validation creates no native file.
Each generated file has a source/library hash manifest. `logs/development.jsonl`
records command argv, stdout/stderr and actual exit codes; `logs/phase3b.jsonl`
records native verification and source/output hashes. Native tests have a separate
`logs/phase3b-tests.jsonl`. No dependencies are installed.

## Schema and electrical model

Published schema: `schemas/circuit-v2.schema.json`. Its complete used keyword
subset is validated in `tools.synthesis.schema`; domain checks resolve installed
libraries. Schema v1 remains unchanged. Components carry:

- `reference`, `symbol` (installed library ID), `value`;
- complete `pins`: each actual pin maps to a declared net or an explicit
  `{"no_connect": "reason"}` object;
- `footprint`: real library ID and identity `pad_to_pin` mapping for physical
  components, or null for virtual power symbols;
- optional `at: [x_mm,y_mm]` on the 1.27 mm grid and `rotation` 0/90/180/270.

Nets are objects with `name` and `kind` (`signal` or `power`). All pins, including
hidden ones, must be accounted for. Duplicate JSON keys, references and net names,
unknown fields, invalid pins, singleton/unused nets, missing power connections,
illegal NC mappings, multiple push-pull/power outputs and signal outputs assigned
to power rails are rejected. Other electrical-type interactions remain subject to
real native ERC; no bespoke compatibility table replaces it. Generic library
symbols are geometry/electrical metadata, not manufacturer verification.

Power-input nets require actual power-output semantics. An external connector is
passive in KiCad; explicitly requested PWR_FLAG symbols model an external source.
Each such net requires a connector/physical-output endpoint and a written supply
justification in `power_sources`. Flags are not automatically inserted. NC on power
pins is rejected. Global power symbols must keep their native value/net identity.

Hidden pins are read from the installed definitions, explicitly mapped and exposed
in the embedded copy; pin numbers, names and electrical types are retained. The
original library file is untouched. Coincident distinct-number pins are accepted
only when their wire assignments agree; conflicting escapes fail. Multi-unit or
alternate-body symbols and duplicate-number stacks remain explicitly unsupported
by the existing resolver. A real 48-pin 74ALVC164245 integration fixture validates
hidden-pin exposure, explicit NCs, native ERC and all 50 physical endpoints including
its supply connector. This is an isolated test fixture, not a proposed product.

## Generic placement and wiring

The engine uses supplied placements or a deterministic grid. It transforms actual
pin coordinates and directions, reserves symbol envelopes and text space, and
creates outward pin escapes. Signal nets route as orthogonal trees on a 1.27 mm
grid using direction-aware pathfinding with bend/crossing penalties and three
deterministic net-order attempts. Collinear edges merge, unused escape tips are
pruned, and branch vertices receive junction dots. Supply nets use global labelled
stubs, so disconnected-looking power rails intentionally share explicit labels.

Crossing wires may intersect only at straight interior points without junctions,
labels, pins or segment endpoints. The engine cannot branch at such crossings or
create a third-net crossing. Native export/independent endpoint tests verify that
crossings remain isolated. It never silently replaces failed signal routing with
labels or drops a requested component. Congestion requires a changed placement
or an explicit capability extension. Manual aesthetic inspection is always needed.

## Independent verification

Native ERC includes warnings. The verifier exports XML even when ERC has findings.
It checks the exact physical component set, values, footprint IDs, source library
pins/names/types, all per-net endpoint sets, explicit NC singleton nets, UUID
uniqueness and native/XML identity semantics. Root XML sheet paths are `/`; native
symbol instance paths contain the root UUID. Exported pin functions can carry
KiCad's `_number` suffix; the underlying exported library definitions are compared
exactly against installed definitions.

Virtual power instances do not appear as physical XML components. An independent
saved-file wire/label graph checks their expected endpoints and net labels, while
native instance identity validation includes them. This graph creates electrical
vertices only at actual wire ends, labels, pins and junctions, preserving interior
crossing isolation. XML-tampering negative tests exercise endpoint, function, type,
value and UUID mismatches.

The stock KiCad ignored-check list is retained verbatim in ERC reports. No ignore
settings, global rules or severities are edited. Footprint pad numbering and
identity mappings are checked independently; this does not prove full package fit.

## Planning and approval boundaries

`python -m tools.planning.capabilities <circuit-v2.json>` assesses the generalized
schematic model and reports separate downstream blockers. Layout feasibility, ERC,
datasheets, physical safety and human appearance checks remain separate results.
The original Phase 3A full-pipeline assessor retains its LED qualification and
approval gates. Its historical receipts/artifacts are not rewritten. New backend
files change the conservative implementation binding for future regeneration;
existing approvals are historical evidence, not permission for this new design.

This phase exposes no PCB or routing operation. The v2 model explicitly reports
`pcb_generation_supported=false`, `routing_supported=false`, and approval required.
The legacy PCB path rejects schema v2; it must not be fed a lossy reduced circuit.
Future work needs a reviewed complete v2 physical adapter, virtual/NC handling,
native synchronization/parity verification, placement/routing qualification and
explicit user approval. Approval alone cannot resolve unsupported capabilities.

## Evidence and remaining limits

The 555 design review, calculations, retained TI PDFs and claim hashes are under
`projects/phase3b_555`. `tools.synthesis.evidence` checks reviewed source records,
snapshot hashes, pin claims, documented library discrepancies and supply bounds.
Codex supplies source interpretation; software does not infer ratings from arbitrary
PDF prose or prove source authenticity. Generic passive/LED/connector MPNs and
ratings remain unknown. No inventory, pricing or manufacturing readiness is claimed.

Current limits: one A3 sheet, 1.27 mm grid, 1–40 requested components subject to
geometry/page capacity, single-unit normal-style symbols, 64 nets, identity pad
maps with unique numbered electrical pads, and orthogonal schematics. No hierarchy,
buses, multi-unit gates, arbitrary dense placement, simulation, timing guarantee,
SPICE synthesis, automatic component procurement or physical design is implemented.
Full body graphics and font bounding boxes are approximated; visual inspection
may require placement changes. Supply and LED/timing results remain conditional
on assumptions and operating conditions documented in the review.

## Executed test history

| Scope | Tests | Result | Seconds |
|---|---:|---|---:|
| New synthesis tests | 19 | FAILED (failures=1, errors=2) (exit 1) | 32.05 |
| New synthesis tests | 19 | FAILED (errors=2) (exit 1) | 24.666 |
| New synthesis tests | 19 | FAILED (errors=1) (exit 1) | 36.068 |
| New synthesis tests | 21 | OK (exit 0) | 44.481 |
| Full suite | 99 | OK (exit 0) | 165.039 |
| Full suite | 100 | OK (exit 0) | 134.614 |

Final full suite: **100 passed, 0 failures, 0 errors, 0 skips**. This includes all
77 earlier regression tests and 23 new synthesis tests. Raw command outputs are
in `test-history.json` and existing JSONL logs. Initial failures were genuine:
root-path/pin-name exporter assumptions, route congestion, a rejection-message
assertion, global/local supply labels and an unused escape tip. They were corrected
without suppressing ERC findings. A malformed read-only inspection command also
failed with a quoting SyntaxError and was replaced by a script.
