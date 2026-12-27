# Phase 2C — automatic copper routing

> A record of how this part was built and tested, step by step, on Windows with KiCad 10.0.8. The `logs/` files it names are not in this repository.

The LED PCB is automatically routed and independently checked using the installed
KiCad 10.0.8 / bundled Python 3.11.5 environment. This is a limited, reusable
single-layer router, not a general commercial autorouter or a manufacturing release.
AGENTS.md and Phase 2B Stage 1 code, source hashes, schematic associations,
geometry checks and native DRC reports were reviewed before implementation.

## Run a new revision

```powershell
python -m tools.record_command -- python -m tools.routing projects/led_test/pcb_stage1/led_test.kicad_pcb --config projects/led_test/routing.json --output-dir build/led_routed_revision

$env:KICAD_INTEGRATION='1'
python -m tools.record_command -- python -m unittest discover -s tests -v
```

Every output directory must be new. The existing Stage 1 board, companion schematic,
library table, reports and other nontransient files are hashed before routing and
checked unchanged afterward. Reusing an output directory is refused without
writing a failure file into it. Only files created by the current invocation may
be rolled back. GUI lock/preference files are excluded from immutable source hashes.

`tools.routing.pipeline` runs under workspace Python 3.14; its worker runs under
`C:\Program Files\KiCad\10.0\bin\python.exe`. No dependencies were installed.
Native trace construction uses `PCB_TRACK` start/end/width/layer/net setters,
documented in the official
[KiCad 10 Python API reference](https://docs.kicad.org/doxygen-python-10.0/classpcbnew_1_1PCB__TRACK.html).
The actual installed API was probed and used rather than assuming newer IPC behavior.

## Connectivity, settings and planning

The worker loads the existing native PCB and extracts actual pad centers, shapes,
drills, sizes/bounds, pad numbers, nets, footprint bounds/UUIDs/paths, board outline
and existing tracks. Routing never hardcodes J1/R1/D1 positions. The board outline
must be a closed axis-aligned rectangle; existing copper or unsupported geometry
is not silently discarded. All pads must expose F.Cu copper. Native footprint and
pad identity snapshots are compared after native save/reload.

Measured native constraints for this board are:

| Constraint | Native observation | Configured route |
| --- | ---: | ---: |
| Minimum trace width | 0.20 mm | 0.30 mm |
| Pad clearance (`GetOwnClearance`) | 0.20 mm | 0.25 mm |
| Copper-to-edge minimum | 0.50 mm | 0.50 mm |

The effective-netclass wrapper is not usable in this SWIG build, so the worker
reads the exposed design minimums and per-pad native clearance values. The probe
failure is retained. Complete custom-rule evaluation remains KiCad DRC's job; no
global or project rule/severity settings are changed. Inputs below observed native
minimums, nonfinite values and malformed keepouts fail explicitly.

Configuration fields in `projects/led_test/routing.json` are `trace_width_mm`,
`clearance_mm`, `edge_clearance_mm`, `bend_penalty_mm` and `extra_keepouts_mm`
(axis-aligned `[left,top,right,bottom]` rectangles). A 0.02 mm numerical guard is
added when inflating obstacles, with a further 0.02 mm offset for visibility-grid
coordinates. Actual tracks retain the requested width.

The deterministic rectilinear engine constructs a nonuniform visibility grid from
measured obstacle boundaries, board inset boundaries and terminal escape portals.
It runs a multi-source Dijkstra search with Manhattan segment cost and bend
penalty; no random search or layout-specific coordinate templates are used.
Nets and endpoint choices have deterministic ordering. Multiple endpoints can be
joined by a deterministic nearest-pair spanning strategy.

Footprint graphic/courtyard bounds, foreign-net pad bounds, existing foreign-net
tracks and explicit keepouts are blocked after inflating for trace radius and
clearance. Bounds are conservative rather than exact polygon routing. All
footprint bodies remain blocked during ordinary pathfinding. Pad escape/arrival
corridors may cross only their own terminal footprint's bound and must separately
clear foreign pads, copper, all other footprint bodies, keepouts and board edges.
These limited lead-access corridors are necessary to enter the pads; they are not
general permission to route through a component body. Collinear steps are merged
only along the already checked path. Different nets are never merged.

The LED circuit succeeds entirely on **F.Cu**. No vias, B.Cu traces or copper zones
are created. A failed single-layer search reports its blocked connection/constraints
and does not invent a via-based solution. General second-layer routing, rip-up,
rerouting order optimization and shove routing are not implemented.

## Native and independent validation

All paths must be found before native tracks are added/saved. A temporary revision
is saved and reloaded with pcbnew. Existing footprint/pad UUIDs, references,
values, native paths, pad assignments, positions and layer setup are preserved.
The native connectivity database must report zero unconnected items.

The pipeline copies the same-basename companion schematic and any existing local
project/rule/library files byte-for-byte into its isolated revision. Real DRC uses:

```text
kicad-cli pcb drc --schematic-parity --severity-all --exit-code-violations --format json --output <report> <board>
```

The source DRC is retained, and its `ignored_checks` list must exactly match the
candidate and published revision's list. All reported errors, warnings, exclusions,
unconnected items and parity findings must be absent for acceptance. Candidate DRC
failure retains `drc.json` and `candidate.failed` (a diagnostic file, not an accepted
PCB). Publication occurs only after native DRC and independent physical checks;
a final published-path native DRC must also pass. Any later failure removes only
the new published board, keeps the source intact and writes `failure.json`.

The independent checker reads the saved native S-expression file without importing
the routing engine or using native connectivity results. It verifies unchanged
footprints, layer setup and Edge.Cuts; reference/value/footprint/UUID paths against
the real exported schematic; and every expected pad-net membership. It then builds
a **physical** copper graph using circle/rectangle pads and round-ended orthogonal
trace geometry, not matching net names alone. It checks pairwise cross-net contact
and clearance, track-to-edge clearance and complete connected components per net,
including extra floating track islands. Circular drill voids are excluded from pad
contacts; segments entirely inside a drill void are rejected as nonexistent copper.
The contact/clearance mathematics are separate from the router's inflated-rectangle
pathfinding predicates.

Five pre-existing ignored DRC checks remain unchanged: missing courtyard, track
endpoint centered on via, tuning profile geometries, footprint filter mismatch and
footprint component-type mismatch. No check was disabled to obtain a pass. Their
presence limits what “zero reported findings” establishes. Configured clearance is
also checked independently; no unexplained DRC warning is accepted.

Native save/reload may emit duplicate image-handler diagnostic messages on stderr
when pcbnew initializes a second board in the same process. These are retained in
the exact command logs. They are wx image-loader registration messages, not DRC
warnings, and are not counted as electrical validation results.

## Delivered result and manual inspection

Delivered native board:
`projects/led_test/pcb_routed_r1/led_test.kicad_pcb`.
It has **9 orthogonal F.Cu segments**, 0 vias, 0 zones. All three original airwires
are physically connected, with native DRC exit 0 and zero ordinary findings,
unconnected items, schematic parity findings or warnings. The source had 3 expected
unconnected errors, exit 5. Native identity and independent exported-symbol paths
match; the interactive schematic updater is not part of this routing validation.

The user manually opened this exact routed revision and stated, “Opened successfully
— traces look correct and Unrouted is 0.” The separate `gui-confirmation.json`
records that statement and the output hash. Historical generation-time pending
GUI metadata is preserved. No revision inherits another file's confirmation.

Source board SHA-256:
`a7c2dd7033622aba1f5c0be37a5af0d78a397bdfc4db9b59adc735584e5fe1b9`.
Routed board SHA-256:
`346cbcb877c7de9246f545aa9384965f680f3dbe0e064f8b251f1795e73eda46`.
The protected Stage 1 board and schematic remain unchanged. Full source hashes,
measured input geometry, candidate/reloaded geometry and output hashes are retained.

## Tests, failures and exact evidence

New regression tests run the real router and native KiCad, without mocked routing
returns. They cover valid routing/DRC/physical endpoints, deterministic routes,
native identity/source preservation, real obstacle-detour board generation,
insufficient clearance/width, impossible routes, transaction rollback, refusal to
overwrite existing outputs, deleted-trace disconnections, incorrect-net shorts
(also checked by real KiCad DRC), drill-void copper, malformed inputs, unsupported
vias and existing foreign-track obstacles. Synthetic negative fixtures are explicit
geometry edits to real generated boards or measured native-board models.

The first complete suite ran **63 tests in 74.638 s**, exit 1: 62 passed and one
drill-void negative failed. A nominal tiny segment inside a drill could join another
trace centerline in the graph even though the drill removes that copper. The
checker now explicitly rejects entirely drilled-away segments; the test was not
weakened. The corrected complete suite passed **all 63 tests in 68.213 s**, with
zero failures, errors or skips, exit 0. After adding explicit front-side footprint
and front-layer pad-access guards, a focused native routing rerun passed **all 12
tests in 18.296 s**, exit 0. Exact per-method output from all three invocations is
captured in the project's `test-history.json`. The 63 methods comprise the existing
51 Phase 1/2A/2B tests plus 12 Phase 2C methods; parameterized subtests are not
counted as separate methods.

Final revalidation of the delivered GUI-confirmed file passed the updated physical
checker, verified all 17 protected nontransient Stage 1 file hashes plus the original
Phase 2A schematic hashes, and confirmed the output hash matches the manual record.
The direct final native DRC command exited 0 and printed:

```text
Found 0 violations
Found 0 unconnected items
Found 0 schematic parity issues
Saved DRC Report to projects/led_test/pcb_routed_r1/drc-final-audit.json
```

`physical-final-audit.json` and `drc-final-audit.json` retain those checks. The
published board itself was not rewritten for this revalidation.

An earlier routing development attempt failed after saving its internal candidate
because `GetUnconnectedCount` requires the explicit `aVisibleOnly` boolean in this
binding. It was fixed to `GetUnconnectedCount(False)`; no successful board was
published by the failed attempt and the source was unchanged. That initial failed
internal candidate was cleaned before its hash was recorded; its hash is unknown.
Subsequent candidates and delivered files are hashed. Failed-route records include
source hashes and saved-candidate hashes when an internal candidate exists.

Exact command argv, stdout/stderr, exits and timing are in
`logs/development.jsonl`, `logs/phase2c.jsonl` and `logs/phase2c-tests.jsonl`.
Existing Phase 1/2A/2B tests continue to run; bundled-demo Gerber/drill outputs under
build are regression artifacts, not a manufacturing release for this LED board.

## Unsupported cases and engineering limits

- Current independent verification supports unrotated circular/rectangular pads
  and circular drills; rotated footprints/pads, slots, complex/custom pads, copper
  graphics, net ties, nonrectangular outlines, rule areas/zones and arbitrary layer
  changes are unsupported and fail closed where encountered.
- Existing front-layer orthogonal tracks are obstacles or same-net copper; vias,
  copper arcs and second-layer existing routing are rejected. The engine does not
  optimize an already routed board or implement multilayer rescue.
- Conservative bounding rectangles and fixed net ordering can reject a physically
  feasible route. No complete path yields an explicit failure, not a claim of success.
- Native per-pad/global exposed settings are consulted, but the full KiCad rule
  language is not a pathfinding oracle. Final native DRC is mandatory.
- Only this KiCad 10.0.8 / bundled Python 3.11.5 environment was qualified then; since
  2026-12-26 also 10.0.9 / 3.9 on macOS (`tools/kicad_cli/host.py`). Legacy
  SWIG limitations and future API changes remain migration concerns.
- DRC/connectivity and manual appearance do not verify physical component ratings,
  LED behavior, thermal safety, EMC, assembly or regulatory compliance. No manufacturing
  release, component ordering, fabrication submission or copper-zone generation occurred.
