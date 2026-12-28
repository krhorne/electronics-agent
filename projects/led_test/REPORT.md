# Report: led_test

**In short:** A plug, a resistor and an LED: the first schematic and board made with these tools. The board is routed and passes KiCad's checks, and the simulation stays within its limits. It was a test of the tools, so it stops here: no second AI reviewed it, and it was never built.

<!-- progress: written by tools.report -->
**Progress:** ✅✅✅⏭️⏭️✅✅✅⏭️⏭️⏭️⏭️ 6 of 12 steps done, 6 skipped.
<!-- end of progress -->

What is official is in [CURRENT.md](CURRENT.md).

## Needs you

- Nothing. This project is finished.

## How it works

```mermaid
flowchart LR
    supply(["5 V supply"]) ==> J1["J1<br/>two-pin plug"]
    J1 ==> R1["R1, 1 kΩ<br/>sets the current: 3 mA"]
    R1 ==> D1["D1<br/>LED, takes about 2 V"]
    D1 ==>|back| J1
```

5 V comes in on the two-pin plug J1. The current flows through the resistor R1, then through the LED D1, and back to the plug.

The LED takes about 2 V whatever the current is. The other 3 V fall across R1, and 3 V across 1 kΩ let 3 mA flow. So R1 alone sets how bright the LED is.

## Steps

| Step | State | Result | Evidence |
| --- | --- | --- | --- |
| Requirements | ✅ done | 5 V in on a two-pin plug, one LED, one resistor | [README.md](README.md) |
| Parts and calculations | ✅ done | 1 kΩ gives 3 mA, if the LED takes 2 V. No real parts were chosen | [README.md](README.md) |
| Simulation | ✅ done | 2.6 to 3.3 mA through the LED, over supply, resistor and temperature. The LED's model is our own, not a manufacturer's | [results](simulation_r1/run/results.json), [README](simulation_r1/README.md) |
| Plan review | ⏭️ skipped | This early test had no written plan |  |
| Plan approved | ⏭️ skipped | This early test had no written plan |  |
| Schematic | ✅ done | KiCad's rule check: no errors, no warnings. The connections match the description | [schematic](revisions/led_test_r2.kicad_sch), [check](revisions/validation_r2/verification.json) |
| Board | ✅ done | 40 × 25 mm, nine traces on the front, no vias | [board](pcb_routed_r1/led_test.kicad_pcb), [README](pcb_routed_r1/README.md) |
| Board checks | ✅ done | KiCad's rule check: no errors, nothing left open. A second program followed the copper and agrees | [check](pcb_routed_r1/verification.json), [rule check](pcb_routed_r1/drc-final-audit.json) |
| Board review | ⏭️ skipped | No second AI looked at it |  |
| Program | ⏭️ skipped | The board has no processor |  |
| Order files | ⏭️ skipped | Never made. Not for manufacture |  |
| Built and measured | ⏭️ skipped | Never built |  |

## Heat and radio noise

| Estimate | State | Result | Evidence |
| --- | --- | --- | --- |
| Heat | skipped | Not needed: the board lies in open air, without a case, and the LED and its resistor make less than 20 mW together |  |
| Radio noise | skipped | Not needed: nothing on this board switches |  |

## Numbers

Every requirement with a number. "Measured" stays "not yet" until a real board was measured.

| Requirement | Needed | Calculated | Simulated | Measured | Evidence |
| --- | --- | --- | --- | --- | --- |
| LED current | at most 5 mA, the upper bound in the README | 3 mA | 2.60 to 3.34 mA | not yet | [README.md](README.md), [simulation](simulation_r1/run/results.json) |
| Heat in the resistor | at most 62.5 mW, half of its 0.125 W rating | 9 mW | 6.82 to 11.0 mW | not yet | [README.md](README.md), [simulation](simulation_r1/run/results.json) |

## Decisions

| Date | Decision | Why | Also considered | Decided by |
| --- | --- | --- | --- | --- |
| 2026-11-10 | Copper on the front only, no vias | The first router worked on one layer, and three connections fit | Not recorded | Lead AI |
| 2026-11-10 | No real part numbers | Only the tools were being tested | Not recorded | Lead AI |
| 2026-12-27 | Simulate with our own LED model, over ±5 % supply, ±1 % resistor and −20 to 70 °C | No LED was chosen, so there is no manufacturer's model. The tolerances are assumptions | Leaving the simulation out | Lead AI |

## Risks

- The LED's 2 V is assumed, not taken from a data sheet.
- Nothing protects against a reversed plug or too high a voltage.
- No part was chosen, so no rating was checked.

## Changes

- 2026-12-27: report written afterwards, from the files kept with the project.
- 2026-12-27: simulation added, and how the circuit works.
- 2026-12-27: block diagram added, and the step "Program".
