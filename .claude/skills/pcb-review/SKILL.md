---
name: pcb-review
description: Review the routing and placement of a KiCad board - return paths, ground areas, layer changes, supply path from source to capacitor to pin, single vias, USB and Ethernet pairs (impedance, length), clock beside measuring lines, trace width and heat, sensor and protection layout, factory limits. Use it whenever the user asks to check, review or improve a layout, traces, copper, vias, ground plane or routing, asks "is the board good" or "can we order it", or when a board has just been routed or rerouted, even if DRC passed. For the whole design (circuit, calculations, parts) use ee-review, which includes this.
argument-hint: <board file or project revision> [focus]
---

# Review of a routed board

Subject: $ARGUMENTS

DRC compares copper with rules. It cannot see that a return current has no way back, that a capacitor hangs beside the path instead of in it, or that one bad
via takes a chip's supply away, or that a trace is too thin for its current. That is what this review looks for. The product is a short list of findings, each at a place, with a consequence and a fix;
not a list of rules that were looked at.

You review; you do not change the board. Released revisions stay as they are, a fix goes into the next number.

## 1. Know what each line does

A tool can measure a trace, only the circuit says whether the result matters. Before looking at copper read the project's CURRENT.md (is this the official
revision?), the requirements, the circuit and the placing rules, and write down:

- the quiet lines: sensor, amplifier inputs, references, feedback of regulators, oscillator;
- the noisy ones: clocks, data, switch nodes of converters, supply of the processor, and the edge of each (the edge counts, not the frequency);
- the lines with current: supplies, sensor supply, motor or heater, **with amperes at each pin** (step 2), and the way back through ground;
- the critical pins: what is lost or destroyed if this pin is open.

## 2. Run the checks

```
python -m tools.pcb.route_review <board> --quiet 'REGEX' --noisy 'REGEX' --json build/review-<name>/route.json
python -m tools.pcb.currents <board> currents.json --json build/review-<name>/currents.json      # needs numpy
python -m tools.pcb.pcbway holes <board>            # PCBWay's hole distance; other factories have their own limits
python -m tools.pcb.jlcpcb board <order.json>        # if JLCPCB fits the parts: edge distance, tooling holes, vias in pads
```

**Trace width.** DRC only knows a smallest width, not the current: a 0.2 mm trace with 2 A passes. So write `currents.json` for every net above about 0.3 A, for
supplies whose voltage loss matters, and for the ground they return through:

```json
{"copper_um": {"In1.Cu": 15.2, "In2.Cu": 15.2},
 "nets": {"OUT1": {"amps": {"U3.8": 1.9, "J2.1": -1.9}, "max_drop_mV": 50},
          "GND":  {"amps": {"J2.2": 1.9, "J1.2": -1.9}}}}
```

Plus where the current enters the copper, minus where it leaves. Take the amperes from the circuit's own calculations, at the worst corner: effective value for heat, peak for voltage
loss, and also what flows until a fuse or a current limit acts. State where each number comes from. If nobody knows, say so; do not guess one that passes. Copper thickness and
via plating come from the factory (JLCPCB's standard inner layers are half as thick as the outer ones); the tool says when it had to assume them.
It names every trace, via and narrow place in an area that gets more than 10 °C warmer than the board around it, a common design value and not a law. More can be fine
on a cool board, less is needed beside a precision part. `--help` has the method and its limits.

And KiCad's DRC with schematic parity and all severities. `route_review` needs only KiCad, takes seconds (a 4-channel board under a minute); none of the tools changes the board. `--help`
explains each list. All of them are "places to look at", not faults. The printed lists are cut short; read the JSON file.

## 3. Judge what it found

**Return path** (`no_return`, `other_plane`, `layer_change`). Above some 100 kHz the current flows back right under the trace. Where the ground has a gap it goes round it, and
the loop sends and picks up noise. How bad it is depends on the edge and the length:
- clock or fast data over a gap: finding. Crossing a narrow supply track at a right angle for 1 to 3 mm: usually harmless; say so and go on.
- slow lines (enable, power good, reset): harmless, unless they leave the board on a cable.
- a layer change of a clock without a ground via within about 1 to 2 mm: finding.
- over a supply area instead of ground: fine only with a capacitor between that supply and ground beside the crossing.

**Supplies** (`supply_pins`, `nets`). Follow the copper yourself from the source through the capacitor to the pin; the tool gives distances, not the order. The smallest capacitor
belongs within about 2 mm, on the same side, with its own ground via. For a converter find the loop with the switched current (input capacitor, switch, diode): it is the most
important few millimetres on the board.

**Width** (`currents`). For each place listed: is the current real and lasting? Then name the width it needs, or a second layer or more vias. A thin piece of 1 or 2 mm between wide ones stays cooler than the
formula says; a long one does not. Compare the voltage loss with what the load tolerates, not only with heat. In a measuring line even microvolts count.

**Single vias** (`single_vias`). Two for supplies, feedback and set pins, ground pins of regulators and protection parts (docs/engineering-standards.md). For each one that stays,
write what happens when it is open, and whether a test would show it.

**Quiet lines** (`quiet`, `pairs`). Both lines of a pair on the same layers with the same surroundings; equal length matters far less at audio frequencies than equal pick-up. Look for
warm parts and connectors beside precision resistors: a difference of 1 °C across a joint is about 0.4 to 40 µV, depending on the metals.
Copper that several channels share (reference, midpoint, return): calculate the crosstalk from its resistance, and compare it with the requirement.

**USB and Ethernet pairs** (`fast_pairs`, `half_pairs`). The tool holds them against the table in docs/engineering-standards.md, "USB and Ethernet Lines". Here a broken limit is a
finding until you show why not. Read the list of names first: a pair that the tool does not know by name is not checked (`--usb`, `--ethernet`, `--gigabit`).
- impedance: only as good as the layers in the board file. Are they the factory's, and does the order ask for controlled impedance? "NOT checked" is a finding too;
- "no ground under": right under the transformer and between it and the cable socket, wrong everywhere else;
- "branches": right where a USB-C socket joins its two pairs of contacts, else a stub;
- does the board's `.kicad_dru` have the rules from the standards? Without them the next change breaks the pair unseen;
- processor to network chip (RMII): the tool does not check it. Compare the lengths in `nets` yourself.

**Layout rules** (`edge`, `via_in_pad`, `heat_pads`, `stitching`, `test_points`). Go through all eleven in docs/engineering-standards.md, "Layout Rules"; the board's README should name those it
breaks. The numbers are guides: say what a broken one costs here, or that it costs nothing.
- edge: counts for clocks, data and pairs; give `--noisy`, or the tool cannot tell which lines are fast. Slow lines and supplies near the edge are fine;
- vias in pads: a finding unless in a heat pad or filled and capped, and then the order must say so;
- heat pads without vias: a finding only if the part gets hot;
- far from a ground via: matters where fast lines run or change layers near by;
- test points: is each supply reachable with a probe while the board is in its case or on the bench? A test point on a quiet line or a fast pair is a finding;
- the tool does not see antennas and converter loops: look at both, beside the maker's drawing.
A released board that is older than these rules is not wrong because of them: what does no harm belongs under "better in the next revision".

**What no list shows:** look at pictures of each layer (`kicad-cli pcb export svg` or `render`). Ground cut into pieces by rows of vias, long thin necks, protection parts
behind the thing they protect, a capacitor whose ground via is far away, print under parts, a connector with pin 1 turned round, no room for the plug or the screwdriver.

**Crooked lines:** many short pieces and odd angles are no electrical fault, and KiCad does not report them. They show that the last step of the routing was left out
(docs/engineering-standards.md, "Routing", step 8). Count pieces under 0.5 mm and pieces off 45 degrees, name the worst places, and put it under "better in the next revision", unless a kink
narrows a gap, lengthens a fast or quiet line, or separates a pair: then judge it as that.

**The maker's layout page:** is there a table that compares every chip with its own data sheet? Check it against the copper for the critical chips. If there is none, that is a finding; make it for the critical
chips yourself.

**Direction, factory limits, dead ends, bending, order files, heat:** docs/engineering-standards.md, "Board Layout and Finished Boards". Do every point.

## 4. Do not trust your own find

For each serious finding try to prove it wrong: read the coordinates in the board file, look at the picture of that place, calculate the effect. State the size of it (mV, ohm, dB, °C). A
finding without a consequence is a remark. If a number is needed that nobody has, say which measurement gives it.

If you laid out this board yourself, or the same AI did, say so: such a review is good enough to go on working, not to order. The first order needs a review by another AI, or by the reviewer the user chose because no other AI is available (AGENTS.md, "Engineering Decision Ownership").

## 5. Report

1. **Verdict** in one sentence: fine, fine with changes, or not yet.
2. **Must change** before an order: place (part, pin, net, millimetres), what happens, the fix.
3. **Better in the next revision,** same form, briefly.
4. **Looked at and fine:** the main points with their number, so that nobody has to look again.
5. **Not checked,** and why.

Plain words for the user, who knows electronics but not this board by heart. Name places so that they can be found on screen: part and pin first, then millimetres from the corner.
