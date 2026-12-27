# LED PCB — Phase 2B Stage 1

Native board: [led_test.kicad_pcb](led_test.kicad_pcb).
Assigned companion schematic: [led_test.kicad_sch](led_test.kicad_sch).
Input: [../circuit_pcb_stage1.json](../circuit_pcb_stage1.json).

The protected `../revisions/led_test_r2.kicad_sch` remains unchanged. This companion
is a derived copy with real footprint fields and the same schematic root/symbol
UUIDs. Use this footprint-assigned companion for future schematic-to-PCB updates.

## Board and placement

Closed rectangular Edge.Cuts: origin (50,50) mm, **40 × 25 mm**, nominal thickness
**1.6 mm**, two copper layers F.Cu/B.Cu. Footprint bounds must be at least **0.5 mm**
inside the outline and at least **0.5 mm** apart. Conservative native graphic/
courtyard bounding boxes exclude text. The native saved board has three footprints,
six through-hole pads, four outline segments and no tracks, vias or copper zones.

| Ref / value | Real installed footprint | Placement (mm, degrees) |
| --- | --- | --- |
| J1 / 5V_IN | Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical | 55, 60, 0° |
| R1 / 1k | Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal | 62, 57.5, 0° |
| D1 / LED | LED_THT:LED_D5.0mm | 80, 62, 0° |

All pad-to-pin maps are explicitly 1→1, 2→2, as required by native update semantics.
Independent saved-board comparison to the actual Phase 2A XML export confirms:

| Net | Exact pads/pins |
| --- | --- |
| /VCC_5V | J1.1, R1.1 |
| /LED_A | R1.2, D1.2 |
| /GND | J1.2, D1.1 |

## Verification

Real KiCad 10.0.8 schematic ERC on the assigned companion: exit **0**, zero errors
and warnings. Native PCB DRC with schematic parity and all severities: exit **5**,
**3 errors, 0 warnings, 0 exclusions**. All three errors are expected unconnected
items, one for each two-pad net. `violations` and `schematic_parity` arrays are empty.
They were not suppressed: [drc.json](drc.json) retains them and
[drc-classification.json](drc-classification.json) explicitly records DRC failure.
Five pre-existing ignored checks are listed in that report; no severity/exclusion
settings were changed.

The board is **unrouted and not manufacturing-ready**. A successful Stage 1 check
does not mean DRC passes. No release/manufacturing exports exist for this board.

Native `FindFootprintByPath` resolves every exported symbol-instance path to the
intended saved footprint UUID. For these root-sheet symbols, paths are
`/symbol-UUID`, not `/root-UUID/symbol-UUID`. Independent checks validate paths,
references, values, pad numbers, all endpoint sets and the outline after native
serialization. Tests intentionally corrupt paths without changing refs/nets and
show native parity alone cannot prove identity linkage; the separate association
checks reject them. The interactive schematic updater was not executed and no
complete synchronization round-trip is claimed.

The user manually opened this exact board and confirmed that the outline,
footprints and unrouted connections look correct. See the hash-bound
[gui-confirmation.json](gui-confirmation.json). The generation-time pending status
in [verification.json](verification.json) is preserved as historical evidence.

Final complete suite: **51 passed, 0 failures/errors/skips**, in **49.912 s**.
The exact test outputs, earlier failures and exit codes are retained in
[test-history.json](test-history.json) and the workspace logs.

Additional evidence: [native verification](native-verification.json),
[independent verification](independent-verification.json),
[native netlist](netlist.xml), [original-source netlist](source-netlist.xml),
[ERC report](erc.json), [worker plan](plan.json), and installed-library source hashes
inside [verification.json](verification.json).

## Limits

Only KiCad 10.0.8 with bundled Python 3.11.5 is qualified. Layout and geometry are
deterministic; native non-electrical PCB_POINT UUIDs may vary because they lack a
usable SWIG setter. Byte-identical reproduction is not claimed. The confirmed
deliverable is preserved without rewriting those IDs.

Real library geometry is not verification of a physical manufacturer's package,
LED polarity markings or part ratings. The 5 V / 1 kohm / assumed 2 V LED design
still needs physical-part/datasheet, thermal, fault-protection and manufacturing
review. AABB geometry checks are conservative and do not replace a placement
optimizer or design review. Full API research, native synchronization evidence,
failure history and run instructions are in
[../../../docs/phase2b-stage1.md](../../../docs/phase2b-stage1.md).
