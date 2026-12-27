# LED revision 2 — screenshot corrections

Open [led_test_r2.kicad_sch](led_test_r2.kicad_sch). The original schematic is
preserved at `../led_test.kicad_sch`; no open design was overwritten.

The user's screenshot showed a format-conversion banner and overlapping R1 value
and LED_A net label. The generator previously wrote the older `20250114` format.
It now writes `20260306`, confirmed against KiCad's official 10.0.8 source and a
current-format installed demo. Instance properties use current property-level
visibility/autoplace flags, and vertical symbols have reference/value fields to
the right of the body rather than near their top/bottom wire-stub labels.

Real verification results in [validation_r2/verification.json](validation_r2/verification.json):

- ERC exited 0: zero errors, warnings and exclusions.
- XML netlist export exited 0: three components, three nets, six pin endpoints.
- All identities, values, installed electrical types and pin-net membership match
  the original input specification. No electrical changes were made.
- All 24 focused Phase 2A tests passed in 20.639 s, with no skips. The new regression
  checks the current header, property syntax and text clearance at the resistor.
  See [test-results.json](test-results.json) for every method and raw output.

The manifest and verification report record hashes. The original schematic's
manual GUI-open confirmation applies only to its original hash. **The user separately
confirmed revision 2:** “Checked — banner gone and R1 text is clear.” See
[gui-confirmation.json](gui-confirmation.json) for the statement and schematic hash.
No GUI success was inferred from ERC or netlist output. The text-clearance test
uses conservative coordinate bounds; it is not a substitute for visual review.

Existing component-selection and electrical-rating limitations remain unchanged.
No dependencies were installed and no PCB routing was attempted. Command and
validation evidence is appended to the existing Phase 2A/development logs.
