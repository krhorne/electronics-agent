# Report: led_test

**In short:** A plug, a resistor and an LED: the first schematic and board made with these tools. The board is routed and passes KiCad's checks. It was a test of the tools, so it stops here: no second AI reviewed it, and it was never built.

<!-- progress: written by tools.report -->
**Progress:** ✅✅⏭️⏭️⏭️✅✅✅⏭️⏭️⏭️ 5 of 11 steps done, 6 skipped.
<!-- end of progress -->

What is official is in [CURRENT.md](CURRENT.md).

## Needs you

- Nothing. This project is finished.

## Steps

| Step | State | Result | Evidence |
| --- | --- | --- | --- |
| Requirements | ✅ done | 5 V in on a two-pin plug, one LED, one resistor | [README.md](README.md) |
| Parts and calculations | ✅ done | 1 kΩ gives 3 mA, if the LED takes 2 V. No real parts were chosen | [README.md](README.md) |
| Simulation | ⏭️ skipped | Not run for this test |  |
| Plan review | ⏭️ skipped | This early test had no written plan |  |
| Plan approved | ⏭️ skipped | This early test had no written plan |  |
| Schematic | ✅ done | KiCad's rule check: no errors, no warnings. The connections match the description | [schematic](revisions/led_test_r2.kicad_sch), [check](revisions/validation_r2/verification.json) |
| Board | ✅ done | 40 × 25 mm, nine traces on the front, no vias | [board](pcb_routed_r1/led_test.kicad_pcb), [README](pcb_routed_r1/README.md) |
| Board checks | ✅ done | KiCad's rule check: no errors, nothing left open. A second program followed the copper and agrees | [check](pcb_routed_r1/verification.json), [rule check](pcb_routed_r1/drc-final-audit.json) |
| Board review | ⏭️ skipped | No second AI looked at it |  |
| Order files | ⏭️ skipped | Never made. Not for manufacture |  |
| Built and measured | ⏭️ skipped | Never built |  |

## Numbers

Every requirement with a number. "Measured" stays "not yet" until a real board was measured.

| Requirement | Needed | Calculated | Simulated | Measured | Evidence |
| --- | --- | --- | --- | --- | --- |
| LED current | no limit was given | 3 mA, at most 5 mA | not run | not yet | [README.md](README.md) |
| Heat in the resistor | no limit was given | 9 mW, at most 25 mW | not run | not yet | [README.md](README.md) |

## Decisions

| Date | Decision | Why | Also considered | Decided by |
| --- | --- | --- | --- | --- |
| 2026-11-10 | Copper on the front only, no vias | The first router worked on one layer, and three connections fit | Not recorded | Lead AI |
| 2026-11-10 | No real part numbers | Only the tools were being tested | Not recorded | Lead AI |

## Risks

- The LED's 2 V is assumed, not taken from a data sheet.
- Nothing protects against a reversed plug or too high a voltage.
- No part was chosen, so no rating was checked.

## Changes

- 2026-12-27: report written afterwards, from the files kept with the project.
