# LED routed revision — Phase 2C

Open [led_test.kicad_pcb](led_test.kicad_pcb). The companion
[led_test.kicad_sch](led_test.kicad_sch) is copied unchanged from Stage 1. The
GUI-confirmed original `../pcb_stage1/led_test.kicad_pcb` and all its nontransient
deliverables remain byte-for-byte unchanged.

All three original unrouted connections were resolved automatically using the
native pads/nets and a deterministic geometry-aware router. No endpoint coordinates
were assumed by the router. The board remains 40 × 25 mm with the original two
copper layers and unchanged footprints/UUID associations.

| Routing setting | Value |
| --- | --- |
| Layer used | F.Cu only |
| Added segments | 9, all orthogonal |
| Trace width | 0.30 mm |
| Copper clearance | 0.25 mm |
| Copper-to-edge clearance | 0.50 mm |
| Vias / zones added | 0 / 0 |

## Actual validation

Native candidate and final-path KiCad 10.0.8 DRC, with schematic parity and all
severities enabled: **exit 0, 0 ordinary violations, 0 unconnected items,
0 schematic parity issues, 0 warnings**. Five pre-existing ignored checks are
explicitly retained unchanged in [verification.json](verification.json). No rule
was downgraded or disabled. The original board's three unconnected errors remain
in [source-drc.json](source-drc.json); it was not routed in place.

The native save/reload reports zero unconnected items. A separate saved-file
physical copper graph verifies:

| Net | Physically connected pad endpoints |
| --- | --- |
| /GND | D1.1, J1.2 |
| /LED_A | D1.2, R1.2 |
| /VCC_5V | J1.1, R1.1 |

The physical checker uses contact geometry, clearance and drill voids, not net
names alone. All footprint definitions, references, values, pads and UUID paths
remain unchanged and agree with the real exported schematic. The interactive
schematic updater was not executed.

The user manually confirmed: “Opened successfully — traces look correct and
Unrouted is 0.” See [gui-confirmation.json](gui-confirmation.json) for the exact
board hash and statement. The earlier automated report's pending state is historical.

Reports: [published DRC](drc-published.json), [candidate DRC](drc.json),
[physical connectivity](physical-connectivity.json), [native routing geometry/paths](native-routing.json),
[exported netlist](netlist.xml), [routing configuration](routing-config.json),
[validation and hashes](verification.json), and [complete test outputs](test-history.json).

The corrected complete suite passed **63 tests in 68.213 s**, with no failures,
errors or skips. The final focused native rerun passed **12 tests in 18.296 s**.
The earlier 63-method run had one drill-void verifier failure; its raw output and
the fix are retained. Final independent [physical revalidation](physical-final-audit.json)
and [direct native DRC](drc-final-audit.json) also pass, and all 17 protected Stage 1
source files plus the original Phase 2A schematics retain their recorded hashes.

This is a validated routing experiment, **not a manufacturing release**. Physical
part selection/ratings, thermal behavior, EMC and assembly remain unverified.
The router supports a limited single-layer geometry subset and can report failure
for feasible but unsupported layouts; no automatic via rescue is claimed. See
[the implementation report](../../../docs/phase2c.md) for native settings, ignored
checks, test/failure history, rollback behavior and all unsupported cases.
