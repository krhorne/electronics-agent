---
name: emi-sim
description: Estimate the radio noise a board with its cables sends out (against EN 55032 / CISPR 32 / FCC part 15) and what outside radio does to its measurement (IEC 61000-4-3, -4-6), by simulation from the real board file. Use it whenever the user asks for an EMI or EMC simulation, about radio noise, interference, CE or FCC, shielding, ferrites, slower clock edges, noise from a converter or clock, a map of the field, or why a reading changes near a radio or phone, even if they only say "is it too noisy" or "will it pass".
argument-hint: <project or board revision> [question, cables, limit]
---

# Radio noise of a board and its cables

Subject: $ARGUMENTS

Expect ±10 dB at best. That is enough to find the source that dominates, to compare two remedies, and to say "far below", "near" or "far over" a limit. It never says "passes":
only a test in a lab does. Say so in the first lines of the report.

This repository holds no finished example yet. `tests/test_emi.py` shows the calls.

## 1. Find the source and the antenna first

On a small board the traces hardly radiate. The cables do, driven by a few millivolts between two pieces of metal that both have a cable. So ask:

- **What switches fast?** Clocks, data, converters. The edge decides how far up it reaches: strong up to about 0.35 / rise time. Take edges from the data sheet; slowest promised
  edges are not worst case, faster ones are. Include twice as fast ones.
- **What does the return current have to pass?** Few ground pins between two boards, a gap in the ground, an isolation barrier with the capacitance of a converter across it.
- **Which cables leave,** from which side, how long, joined to what?

Rank the sources by a hand estimate (volts across the common piece of inductance, times what a cable makes of them) before building a model. A 1 µA to 5 µA common-mode current on a
1 m cable is already near class B. If this shows one source 20 dB above the rest, model that one.

## 2. What cannot be known

Say it up front: noise of a bought module, of a processor or of a converter chip whose maker gives no waveforms. Do not leave it out silently, since it may be the largest part. Turn the
question round and calculate how many millivolts on each cable would reach the limit; that is a figure one can measure later.

## 3. Model

`tools/emi/` needs numpy (see AGENTS.md on Python environments; do not install anything without permission).

```python
from tools.emi import wires, site
w = wires.Wires()                    # grids for boards (wires.sheet), wires for pins and cables; w.ready(); port = w.at(node)
Z = w.matrix(f, floor=True)          # metal floor of the test site; add series impedances of the source to Z[port, port]
I = w.solve(Z, V)                    # V: site.harmonic(f, clock, volts, site.edge(rise_20_80))
e = site.strongest(w, I, f, site.antennas(3, around=radius))
margin = site.limit(f, "EN 55032 B") - site.dbuv(e)
```

- Take outline, pins, tracks and layer distances from the board file and the stackup, not from memory (a short script in KiCad's own Python writes them out).
- Trace over ground: `site.microstrip`, `site.through`. Its inductance in the ground layer is small beside that of connector pins.
- Cables: at least three layouts (hanging, on the table, all to one side), with and without each optional cable, 1 to 2 m, over the floor. The worst layout is the result.
- A cable whose far end is earthed, such as USB to a computer: lead its wire down to z = 0. It is then joined to the floor. End a wire a little above the floor if it is not.
- Conducted noise below 30 MHz and circuits at the input: KiCad's ngspice through `tools/simulation`.
- Radio coming in: `w.wave()` gives the current in the cable at 3 V/m; feed it into the input circuit with tolerances of its parts. An amplifier turns it into an offset; its data sheet
  gives that as EMIRR. The offset grows with the square of the field.

Run `python -m tools.emi check` at the start and after any change to the solver: ten textbook cases, about a second.

## 4. Believe it only if

- a mesh half as wide changes the result by less than 1 dB;
- the hand estimate is within about 6 dB; explain any larger gap;
- the source agrees between formula and ngspice;
- the result does not hang on one resonance of one cable layout. If it does, say which.

If a run is long, see step 4 of the `thermal-sim` skill for memory and parallel runs (`tools/guard.sh`).

## 5. Remedies, compared in the same model

Calculate each alone and combined, since two of them often do the same job: weaker output setting or slower edge, series resistor at the source, more ground pins right beside the fast ones,
ground without gaps, capacitor across a barrier, shield joined all round at the case, clip-on ferrite (3 to 6 dB, seldom more), metal case.

A remedy can cost accuracy: a slow clock edge adds jitter to the ADC, a capacitor across an isolation barrier lowers its rating. State that beside the decibels.

## 6. Report

README.md in `planning/emi-rN/`:

1. The answer in one or two sentences, with "an estimate, not a test", and whether it disturbs the user's own measurement (often the real question).
2. Table: source, distance to the limit in dB in the worst and a middle layout, frequency.
3. Why: where it comes from, in one picture or three sentences.
4. What helps, by how much, and what it costs.
5. **A cheap test they can do:** a portable radio tuned to a harmonic, a current clamp or near-field probe, the reading with a phone beside the cable.
6. Sources of the numbers, everything assumed, what is not covered.

**Always put it into the project's report too,** in the section "Heat and radio noise", row "Radio noise": the user reads that page and may never open this folder. The table is
`tools.margins.write("noise.json", "dB", solver="tools.emi", rows={"Board as drawn": (0, {"cables on the table": 5, "hanging down": 7})}, files=[board_file], note="Limit for homes, EN 55032 class B.")`: decibels
over the limit, minus is good, one row for each version of the board. Link the README and `noise.json` there, and name each row that goes over the limit under "Risks".

A 3D view helps to see it: the field on a dome around the set-up, and the noise current along every cable. Make it when the numbers stand, from the same model, and link its `index.html` in the
row "Radio noise": the report shows it in the page.

```python
from tools.emi.view import layout, write     # I: the solutions of w.solve(), one row for each frequency; usb, supply: any node of the cable
hanging = layout("Hanging down", w, f, {"Clock": {"As drawn": I, "With ferrites": I2}}, cables={"USB cable": usb, "12 V cable": supply}, marks={"Board": (0, 0, .8)}, radius=radius)
write("view", "Radio noise of board r1", [hanging, on_the_table], guesses={"Cautious": {"Clock": volts}, "Expected": {"Clock": less}}, lines=("Clock",))
```

Give `radius` as in `site.antennas`: then the large number is the one of the study. Compare it, and look at the page before you link it. About 40 frequencies are enough; take the worst ones along.
