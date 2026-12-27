# Phase 2A — native schematic generation

> A record of how this part was built and tested, step by step, on Windows with KiCad 10.0.8. The `logs/` files it names are not in this repository.

The generator writes editable `.kicad_sch` files and targets KiCad 10.0.8; since
2026-12-26 also 10.0.9 on macOS (`tools/kicad_cli/host.py`).
It uses Python's standard library and the actual installed `.kicad_sym` files.
No packages were installed. This phase implements schematic generation and
verification; PCB creation/routing is not implemented or attempted.

## Input contract

Use [the LED specification](../projects/led_test/circuit.json) as an example.

| Field | Contract |
| --- | --- |
| `schema_version` | Integer `1` (boolean values rejected) |
| `name` | Project name beginning with a letter; letters, digits, `_`, `-`; at most 48 characters |
| `components` | Array of 1–12 components |
| `nets` | Unique array of declared net-name strings, each with at least two connected pins |
| `supply_voltage_v` | Optional positive finite number; metadata, not a simulated source |
| `description` | Optional nonempty text |
| `notes` | Optional array of nonempty strings |

Each component requires `symbol` (installed `Library:Symbol`), `reference`
(for example `R1`), `value` (text) and `pins` (object mapping **string pin
numbers** to declared net names). Optional `at: [x_mm, y_mm]` sets its position;
rotation is not supported. References are unique case-insensitively. Pin maps
must assign every supported library pin exactly once. There is no implicit
ground, net merging, auto power flag or silent no-connect insertion.

Unknown fields, duplicate JSON keys, malformed JSON, NaN/Infinity, invalid IDs,
missing installed libraries/symbols, nonexistent pin numbers, unassigned pins,
undeclared/unused/single-ended nets and duplicate references are rejected. The
library ID is restricted to safe nickname/name characters; arbitrary paths are
not interpreted as library IDs. `--library-root` supports a directory of native
symbol libraries whose nicknames match their filenames. Custom symbol-library
table aliases and external environment-variable expansion are not implemented.

## Generation and preservation

```powershell
python -m tools.record_command -- python -m tools.schematic generate projects/led_test/circuit.json --output build/led_revision/led_test.kicad_sch
python -m tools.record_command -- python -m tools.schematic verify projects/led_test/circuit.json build/led_revision/led_test.kicad_sch --output-dir build/led_revision/validation
```

Global options precede `generate` or `verify`: `--log`, `--kicad-cli`,
`--library-root`. Defaults reuse the installed CLI discovery and
`logs/phase2a.jsonl`. Output schematic files and verification directories must
be new. Use a new revision path to preserve originals.

`Library.resolve()` parses installed definitions, follows same-library `extends`
chains, flattens inherited properties/graphics, resolves pin names/numbers,
coordinates and electrical types, and records library SHA-256 hashes. Both direct
and inherited symbol generation have been exercised with real KiCad.

The emitted file has a distinct `electronics_agent` generator identifier, UUIDs
for schematic/symbols/pins/wires/labels, embedded definitions and project/root-sheet
instance paths. It uses KiCad 10.0.8's current `20260306` schematic file format and
native labelled wire stubs. Root-sheet local labels connect equal net names.
KiCad exports these as `/NET`; comparison adds exactly this root prefix and does
not discard arbitrary hierarchy. The project name in instance paths is the
output file stem. Embedded definitions make symbol geometry editable without
inventing symbols. A `.kicad_pro` configuration file is not generated in this phase.

The schematic structure follows the official
[schematic format reference](https://dev-docs.kicad.org/en/file-formats/sexpr-schematic/)
and installed example files. Installed CLI help is the authority for invocation
flags; netlist export uses `sch export netlist --format kicadxml`.

The current version is confirmed in the official
[10.0.8 format-version header](https://gitlab.com/kicad/code/kicad/-/raw/10.0.8/eeschema/sch_file_versions.h)
and installed `complex_hierarchy/ampli_ht.kicad_sch` demo. Revision 2 also emits
current property-level `hide`, `show_name`, `do_not_autoplace` flags, body style and
position-file inclusion. The earlier `20250114` header was readable but triggered
the older-format conversion banner seen in the user's screenshot. Vertical-symbol
reference/value fields now sit beside the body, clear of the net-label stubs.

## Validation and evidence

`verify` runs real schematic ERC with error and warning severities and
`--exit-code-violations`, and exports a native KiCad XML netlist. Both operations
are attempted if ERC has findings; an ERC failure still fails overall verification.
Netlist comparison rejects missing/extra components, changed values or library IDs,
missing/extra/swapped/duplicated pin endpoints, unexpected nets and electrical-type
mismatches. Expected pin types come from the installed libraries, not the input
JSON. Existing automation checks source hashes before/after native CLI operations.

A successful verification directory contains `erc.json`, `netlist.xml` and
`verification.json`. The latter records source/artifact hashes, actual exit codes,
findings, connectivity, pin types and **pending** manual GUI compatibility. It
does not convert CLI success into a GUI compatibility claim.

```powershell
$env:KICAD_INTEGRATION = '1'
python -m tools.record_command -- python -m unittest discover -s tests -v
```

The tests exercise real installed libraries/CLI, parser round-trips, inheritance,
UUIDs, embedding, instance paths, preservation, the public verification CLI,
input rejection and tampered netlists. Existing Phase 1 tests remain in the suite.
Negative tests intentionally provoke failures; a passing negative test means the
failure was correctly detected. No subprocess mocks are used in Phase 2A tests.
Without `KICAD_INTEGRATION=1`, installed-tool tests are explicitly skipped; that
mode is not evidence of KiCad integration success.

See [the LED project report](../projects/led_test/README.md) for actual observations.
All test runs in this phase were executed with integration enabled:

| Run | Tests executed | Reported test time | Process exit |
| --- | ---: | ---: | ---: |
| Initial generator/negative tests | 35 | 17.021 s | 0 |
| Electrical types, inherited generation and design arithmetic added | 37 | 30.446 s | 0 |
| Final verification-summary assertions | 37 | 25.847 s | 0 |
| Focused Phase 2A rerun after manual-confirmation CLI addition | 23 | 19.786 s | 0 |
| Revision 2 format/property and resistor field-clearance regression | 24 | 20.639 s | 0 |

No tests were skipped in these runs. The project `test-results.json` snapshots
every method/status and raw output from the final full-suite run;
`test-results-post-gui.json` retains the focused rerun output. To snapshot actual logged
evidence for revision 2, see `projects/led_test/revisions/test-results.json` (24
methods, no skips). To snapshot actual logged
evidence for a project with new manifest/result paths, run
`python -m tools.record_command -- python -m tools.schematic.evidence`.
It checks source hashes and refuses incomplete/failing/skipped suite output; it
does not synthesize test passes or overwrite existing evidence snapshots.

`logs/development.jsonl` retains every recorded shell/native command, exit code,
stdout/stderr and complete unittest results. `logs/phase2a.jsonl` records project
generation/verification; `logs/phase2a-tests.jsonl` records native test commands,
expected rejection results and generated artifacts. The existing integration/unit
logs continue to hold Phase 1 evidence. File edits use `apply_patch`, not shell
commands. An initial inspection Python expression failed because of PowerShell
quoting; the subsequent native library resolver inspection succeeded. The initial
connectivity comparison failed on KiCad's `/` local-net prefix, was fixed, and
passed on fresh output paths. Both failures are retained rather than replaced.

## Supported scope and remaining limitations

- One A4 sheet, 1–12 ordinary single-unit symbols, one graphical style, 0° placement.
  Multi-unit/alternate-style symbols, stacked/duplicate-number pins, hidden pins,
  power/virtual instances, hierarchy, buses and intentional no-connects are rejected.
- A simple spaced grid and outward labelled stubs are used. Endpoints must lie on
  the 1.27 mm grid and fit the supported geometry envelope. This is not a general
  schematic placement/wire-layout optimizer. Visual readability requires review.
- The installed library symbols in the LED example are generic. LED forward
  voltage, safe current, resistor tolerance, connector rating and physical footprints
  require later manufacturer-part selection/datasheet review. No MPNs are fabricated.
- No SPICE simulation, physical assembly, thermal test, electrical safety validation,
  PCB/firmware/mechanical generation, fabrication submission or ordering is performed.
- ERC honors KiCad's existing check settings. It does not establish circuit behavior
  or safety; report `ignored_checks` records the disabled checks without changing them.

## Manual GUI-open gate

For each new schematic, open it manually in KiCad
10.0.8. For this test, the file is
`projects/led_test/led_test.kicad_sch`. Check that it loads
without parse/rescue dialogs; J1, R1 and D1 appear;
references/values and the three nets are readable; and the LED cathode/anode and
connector polarity agree with the specification. Report errors or confirmation
in chat. Until that confirmation arrives, GUI compatibility remains
`pending_manual_open_confirmation`. Saving the file is unnecessary for this check;
if you do save edits, rerun verification into a new directory because hashes change.

The user has now confirmed this LED schematic: “Opened successfully — symbols and
labels look correct.” The hash-bound record is
[gui-confirmation.json](../projects/led_test/gui-confirmation.json). The generator
and automated verification still default to pending for every new output. Record
only an actual user's manual-open confirmation with the explicit `confirm-gui`
subcommand; its required `--statement` is user-reported evidence, not an automated
GUI test. Historical CLI reports are preserved rather than rewritten.

The subsequent screenshot identified an older-format banner and a resistor-value
overlap in that original file. The corrected revision is
[led_test_r2.kicad_sch](../projects/led_test/revisions/led_test_r2.kicad_sch).
The original user's confirmation does not extend to this new file hash. The user
separately confirmed revision 2: “Checked — banner gone and R1 text is clear.”
That new hash-bound statement is recorded in
`projects/led_test/revisions/gui-confirmation.json`; automated verification remains
historical evidence of its pre-confirmation state.
