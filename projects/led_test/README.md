# LED schematic test — Phase 2A

**Latest revision:** [led_test_r2.kicad_sch](revisions/led_test_r2.kicad_sch).
The screenshot of the original showed an older-format banner and R1/LED_A text
overlap. Revision 2 corrects the header/property syntax and vertical-symbol field
placement. See [the revision report](revisions/README.md). Original evidence below
is preserved. Revision 2 has its own user confirmation that the banner is gone and
R1 text is clear, recorded against the revision's hash.

This project was generated from [circuit.json](circuit.json), using actual installed
KiCad 10.0.8 symbols. The editable native file is
[led_test.kicad_sch](led_test.kicad_sch). The user manually opened it successfully
and confirmed its symbols/labels; [gui-confirmation.json](gui-confirmation.json)
records that statement and file hash. It is a schematic automation test, not a
manufacturing-approved device.

## Requirements and circuit

- Regulated, external **5.0 V nominal** input: J1 pin 1 positive, pin 2 return.
- R1 **1 kohm** in series from `VCC_5V` to `LED_A`.
- D1 generic LED: pin 2 anode on `LED_A`, pin 1 cathode on `GND`.
- Installed symbols: `Connector_Generic:Conn_01x02`, `Device:R`, `Device:LED`.
  All six pins resolve to electrical type `passive`. The installed LED definition
  identifies pin 1 as K and pin 2 as A; no guessed pin numbering is used.

| Specification net | Exact expected pin membership |
| --- | --- |
| VCC_5V | J1.1, R1.1 |
| LED_A | R1.2, D1.2 |
| GND | J1.2, D1.1 |

For calculation only, assume LED forward voltage **2.0 V**. Nominal current is
`(5 - 2) / 1000 = 3 mA`, and nominal resistor dissipation is
`(0.003 A)^2 × 1000 ohm = 0.009 W = 9 mW`. With zero LED forward drop, exactly 5 V and
nominal 1 kohm, current is bounded at **5 mA** and resistor dissipation at **25 mW**.
Select a resistor rated at least 0.125 W after thermal/datasheet review. This is a
design requirement, not a claim that a physical part has been selected or tested.

The assumed LED drop is not a datasheet specification. Supply tolerance, resistor
tolerance, fault protection, reverse supply/LED voltage, connector pinout and actual
LED current ratings remain unverified. No manufacturer part numbers or physical
footprints were selected. These are outstanding design concerns.

## Observed verification

Final CLI verification is retained in [validation_final/verification.json](validation_final/verification.json):

- KiCad 10.0.8 ERC: exit 0, **0 errors, 0 warnings, 0 exclusions** in the report.
- KiCad XML netlist export: exit 0; **3 components, 3 nets, 6 pin endpoints**.
- Exported component identities, values, library IDs, every net's exact pin membership
  and all six pin electrical types match the input and installed libraries.
- Source schematic SHA-256 remained unchanged during both native operations.
- No schematic project rule/exclusion settings were created or altered. ERC reports
  four pre-existing ignored checks: single global label, four-way junction, SPICE
  model issue and footprint filter. See the full [ERC JSON](validation_final/erc.json).

The earlier `validation` and `validation_v2` directories retain debugging evidence:
the first netlist comparison failed because exported local net names include a
root `/`; `validation_v2` passed connectivity after that fix. `validation_final`
adds electrical-type comparison and the consolidated verification JSON.

See [the executed-test record](test-results.json) for each test method and actual
full-suite exit/output (37 passed), plus [the focused post-confirmation rerun](test-results-post-gui.json)
(23 passed). See [library_manifest.json](library_manifest.json) for the
generation-time installed library hashes/pins. The complete logs, not in this repository, were
`../../logs/development.jsonl`, `../../logs/phase2a.jsonl` and
`../../logs/phase2a-tests.jsonl`.

## Manual GUI confirmation and remaining scope

**GUI open is confirmed by the user:** “Opened successfully — symbols and labels
look correct.” The explicit question named KiCad 10.0.8 and checked load/rescue
errors and readable J1/R1/D1/net labels. The separate confirmation records the
current schematic SHA-256; it does not apply to future revisions. Historical
generation/CLI reports retain `pending_manual_open_confirmation` and
`gui_confirmation: null`, reflecting their state before the user's confirmation.
Those automated checks did not satisfy the manual gate on their own.

No PCB or routing was attempted, and no full `.kicad_pro` configuration, firmware,
enclosure, procurement BOM or manufacturing exports were generated for this test.
A passing ERC does not prove electrical function, component ratings or safety.
