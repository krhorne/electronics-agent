# Phase 2B Stage 1 — native, placed, unrouted PCB

> A record of how this part was built and tested, step by step, on Windows with KiCad 10.0.8. The `logs/` files it names are not in this repository.

Implemented after reading AGENTS.md and reviewing Phase 1 CLI execution/logging,
Phase 2A installed-library resolution, native schematic generation, exported
netlist checking and hash-bound manual GUI confirmation. The protected original
schematics, including `revisions/led_test_r2.kicad_sch`, were not modified.

## Research and method decision

| Candidate | Observed local support | Decision |
| --- | --- | --- |
| Workspace Python | 3.14.5; normal `import pcbnew` unavailable | Orchestration and standard-library validation only |
| KiCad bundled Python | `C:\Program Files\KiCad\10.0\bin\python.exe`, 3.11.5; imports pcbnew 10.0.8 | Use an isolated worker for native footprint loading, board construction, save/reload and path lookup |
| IPC Python client | `kipy` and `pynng` absent in both interpreters; bundled Python also lacks `google`/protobuf | No installation performed; IPC client calls were not exercised |
| KiCad CLI | 10.0.8; real help exposes fp/jobset/pcb/sch/sym/version, no api-server | Use existing CLI wrappers for ERC/netlist, and logged direct DRC with parity |

The installed `_pcbnew.pyd` references `python311.dll`; importing it in arbitrary
CPython 3.14 is not a supported ABI arrangement. The successful import/build
tests use the bundled 3.11 interpreter, not a copied extension or PYTHONPATH trick.
`tools/pcb/probe.py` retains a reproducible read-only probe;
their exact output is in `logs/development.jsonl`.

The official [IPC developer documentation](https://dev-docs.kicad.org/en/apis-and-binding/ipc-api/for-addon-developers/)
states that KiCad 9/10 IPC requires a running GUI and enabled API server, supports
PCB-editor integration, and lacks KiCad 11's headless server/export support. IPC
does not depend on KiCad's embedded CPython ABI, which makes it the preferred
long-term interface. A live server/API-enable state was not tested here because
the required Python client/transport is absent. No virtual environments or packages
were installed automatically.

The pinned [10.0.8 board command definitions](https://gitlab.com/kicad/code/kicad/-/raw/10.0.8/api/proto/board/board_commands.proto)
contain board-enabled-layer control, net queries and geometry/connectivity utilities.
`UpdateBoardStackup` is explicitly marked not implemented there: message presence
alone does not prove a working runtime operation. These source checks are not
reported as executed IPC calls.

The [legacy-binding documentation](https://dev-docs.kicad.org/en/apis-and-binding/pcbnew/)
confirms standalone use and deprecation. For this exact installed environment,
**bundled Python 3.11.5 + pcbnew 10.0.8 is the working, dependency-free headless
choice**. It is version-pinned behind a small worker and must be requalified for
other versions; it is not a future-proof replacement for IPC.

## Structured specification and usage

The original `projects/led_test/circuit.json` remains intact. Its explicit Stage 1
extension is [circuit_pcb_stage1.json](../projects/led_test/circuit_pcb_stage1.json).
The extension adds a `pcb` object specifying source schematic, Phase 2A exported
netlist, origin/dimensions/thickness, two copper layers, edge/gap constraints and
one real installed footprint mapping per reference. Each mapping includes
`library_id`, `pad_to_pin`, explicit `pad_nets`, and `[x_mm,y_mm,rotation_degrees]`
placement. The common components/pins/nets remain independently validated by the
Phase 2A schema after removing only this PCB-specific extension.

```powershell
python -m tools.record_command -- python -m tools.pcb projects/led_test/circuit_pcb_stage1.json --output-dir build/led_pcb_revision

$env:KICAD_INTEGRATION='1'
python -m tools.record_command -- python -m unittest discover -s tests -v
```

The output directory must be new. Global `--log` precedes the specification path
for `tools.pcb`. The Phase 2B extension is consumed by `tools.pcb`, not directly by
the original `tools.schematic` command. No board or schematic is overwritten.

The generator loads the exact installed `.kicad_mod` files with native
`FootprintLoad`, verifies pad-number coverage against installed symbol pins,
and hashes the library sources. Native synchronization requires pad number to
equal symbol pin number: nonidentity remaps are rejected, not silently applied.
Explicit pad nets must agree with component pins and the real KiCad-exported
netlist. A missing footprint, missing/extra pad, wrong map or wrong net fails.

The companion `led_test.kicad_sch` is a **derived copy** of the protected revision
2 schematic with footprint assignments and matching project-instance name. Root
and symbol UUIDs, references, values and electrical connectivity are preserved.
Both original and assigned schematics are exported with real KiCad, and their
identities/endpoints are compared to the retained Phase 2A netlist. A local
`fp-lib-table` points to the installed libraries without changing global settings.
No full project configuration or manufacturing rule set is generated.

The worker creates a native `BOARD`, enables two copper layers, adds nets,
real footprints/pads and four closed Edge.Cuts segments, places components, saves
and reloads the board. It adds no tracks, vias, copper arcs or zones. Conservative
footprint graphic/courtyard bounding boxes, excluding text, must clear board edges
and each other by the explicit constraints. These AABB checks can reject a layout
that would pass an exact polygon test; they are intentionally conservative, not
a general placement optimizer. Real DRC is an additional check.

Placement, geometry, net associations and exposed object UUIDs are deterministic.
Native `PCB_POINT` reference markers are not wrapped with usable setters in this
SWIG build. Their non-electrical UUIDs may vary: binary-identical board files are
not promised. The repeatability regression ignores **only point UUIDs**, retaining
all point coordinates and every other geometry, placement, net and exposed UUID.
The manually opened deliverable is preserved at its confirmed hash.

## Native synchronization semantics and their limits

The pinned [native updater source](https://gitlab.com/kicad/code/kicad/-/raw/10.0.8/pcbnew/netlist_reader/board_netlist_updater.cpp)
matches the timestamp/UUID branch by exported component sheet path plus symbol
UUID. The root-sheet XML export has `sheetpath tstamps="/"`; its PCB footprint
path is therefore **`/symbol-UUID`**, not `/root-schematic-UUID/symbol-UUID`.
Installed native demo boards confirm this convention. Footprint UUIDs are distinct
from symbol UUIDs; the footprint's `path` carries the association.

Validation goes beyond matching references and nets:

1. Construct path from actual exported `sheetpath` + `tstamps`.
2. Preserve the source symbol instance UUIDs in the assigned companion schematic.
3. Independently read the saved PCB and compare every footprint path to that export.
4. Native-deserialize the board and call `BOARD.FindFootprintByPath(KIID_PATH(...))`,
   verifying that the returned footprint UUID is the actual intended footprint.
5. Deliberately corrupt a path while leaving references/nets unchanged; both the
   native lookup check and independent checker reject it.

Native DRC `--schematic-parity` is also run against the same-basename companion
schematic, but it is **not proof of UUID association**. The pinned
[parity provider source](https://gitlab.com/kicad/code/kicad/-/raw/10.0.8/pcbnew/drc/drc_test_provider_schematic_parity.cpp)
looks up footprints by reference. A real negative test demonstrates that a bad
UUID path still has no parity findings while the separate association checks fail.

This proves the native UUID lookup predicate and exported association data for the
supported root-sheet case. The interactive “Update PCB from Schematic” updater
was **not executed**; it is not exposed as a usable SWIG updater in this installation.
No complete interactive synchronization round-trip is claimed. Use the assigned
companion schematic for future updates: the protected Phase 2A file has blank
footprint fields and is not the footprint-assigned update source. Sheetfile metadata
may be normalized by a future GUI update without changing the UUID association.

## Actual board validation and manual inspection

See [the project report](../projects/led_test/pcb_stage1/README.md) for dimensions,
coordinates, all six endpoints and exact DRC results. The board has **three
expected unconnected errors**, exit **5**, zero warnings and no other findings.
`drc_passed` remains false, `manufacturing_ready` false and `routed` false. The
generator's successful Stage 1 process status means the only DRC findings are the
explicitly expected unrouted connections; it does not mean DRC passed. Counts are
checked against the predicted number of unrouted connections.

Five existing DRC checks remain ignored by the active default configuration:
missing courtyard, track endpoint centered on via, tuning profile geometries,
footprint filters mismatch and footprint component-type mismatch. The generator
does not add exclusions or change their severities. Courtyard presence is checked
separately before generation. Reports retain `ignored_checks` and all findings.

The user manually opened the exact board and confirmed “Opened successfully —
outline, footprints and unrouted connections look correct.” A hash-bound record is
stored in `gui-confirmation.json`. Automated generation reports remain historical
pending records from before that confirmation. No GUI inspection is inferred from
DRC, and no new revision inherits this confirmation.

## Executed test/failure history

| Full suite invocation | Observed result | Reported test time | Exit |
| --- | --- | ---: | ---: |
| Initial new PCB test module | 39 counted entries; 38 existing tests passed, 1 module-load syntax error; no PCB tests loaded | 32.987 s | 1 |
| Syntax corrected | 51 methods; 50 passed, 1 byte-serialization determinism failure | 51.195 s | 1 |
| Attempt to set unwrapped PCB_POINT UUID | 38 methods passed; PCB class setup errored before its 13 methods ran | 29.360 s | 1 |
| Correct supported deterministic-placement scope | **51 methods passed, 0 failed/errors/skipped** | **49.912 s** | **0** |

Final count: 14 Phase 1 framework tests + 24 Phase 2A tests + 13 Phase 2B tests.
Subtests are not separate method counts. New tests cover real generation/parity,
all endpoints, native identity lookup, deterministic placement/geometry, source
preservation, overwrite rejection, invalid footprint/pad/mapping/net/dimensions,
overlap/edge clearance, open outline, illegal copper and tampered association paths.

After the full suite, the delivered, GUI-confirmed board was checked again with
the direct native DRC command. Its recorded KiCad exit code is **5** (the surrounding
PowerShell tool reported batch status 1 for that invocation); the complete native
command record is `pcb_stage1/drc-final-command.json`. Its exact stdout was:

```text
Found 0 violations
Found 3 unconnected items
Found 0 schematic parity issues
Saved DRC Report to projects/led_test/pcb_stage1/drc-final-audit.json
```

An independent follow-up JSON assertion exited 0 and verified that all three
findings are error-severity `unconnected_items`, with no ordinary violations,
warnings or parity issues. This repeat check did not change the board hash.

Other observed development failures were retained and resolved/documented:

- Initial console output could not print a captured Unicode character through
  Windows cp1252. Capture was already logged; `record_command` now prints UTF-8.
- Native generation attempt 1 used read-only `m_Uuid`; changed to exposed `SetUuid`.
- Attempt 2's independent checker assumed old net-code serialization; updated for
  KiCad 10.0.8's name-only pad `(net "/NAME")` fields after inspecting native output.
- The unused point-cast capability probe returned TypeError; no unsafe pointer
  casting or dependency installation was used to work around the API gap.

All command output/exit codes are in `logs/development.jsonl`; generation and DRC
evidence is in `logs/phase2b.jsonl`; native regression/negative evidence is in
`logs/phase2b-tests.jsonl`. The project contains snapshots of the exact suite runs
and final per-method output in `test-history.json`. Initial failed generation
artifacts remain under `build/pcb-stage1-attempt*`; test artifacts are under
`build/pcb-stage1-tests-*`. File edits use apply_patch rather than shell commands.

## Remaining engineering limits

This is a placed, unrouted topology/package-mapping test. Generic library package
geometry does not verify a purchasable LED/resistor/connector, pin polarity markings
on a physical part, voltage/current/power/temperature ratings or availability.
Resistor tolerance, supply fault protection, physical assembly, signal/EMC and
manufacturability remain unverified. No routing, fabrication submission, component
ordering or LED manufacturing export was performed. Existing Phase 1 regression
tests still export bundled-demo Gerbers/drills under build as test artifacts;
those are not LED release files.

Only this Windows KiCad 10.0.8 / bundled 3.11 build was qualified then; since 2026-12-26
also 10.0.9 / 3.9 on macOS (`tools/kicad_cli/host.py`). Stage 1 supports
two-layer rectangular boards and simple front-side footprints with unique numbered
pads and one root schematic instance. Hierarchy, duplicate pad numbers, arbitrary
pin renumbering, holes without symbol pins and advanced stackups are not supported.
There is no release approval or claim of a passing full DRC, safe electrical behavior
or completed interactive synchronization.
