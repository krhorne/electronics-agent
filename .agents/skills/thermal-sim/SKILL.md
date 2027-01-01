---
name: thermal-sim
description: Simulate how hot a board, its chips and its case get, in 3D with real air flow, conduction and radiation, including the warm-up after switch-on, a hot room, sun and case variants. Use it whenever the user asks for a thermal or heat simulation, whether something gets too hot, if a case needs air slots, a heat sink, aluminium or a fan, what a sealed (IP67) box does to the temperatures, how long to warm up before calibrating, or how warm the room may be, even if they only say "will it overheat" or "did we check the heat".
argument-hint: <project or board revision> [case, room temperature, question]
---

# Heat of a board in its case

Subject: $ARGUMENTS

**Required before an order for every board in a closed case** (docs/engineering-standards.md, "3D heat simulation").

The result has to answer the user's question with a temperature, a limit and a margin, and say what they can measure to check it. The maths is
the easy part; most errors come from the inputs, above all from the heat each part really makes. Spend the effort there.

This repository holds no finished example yet. `tests/test_thermal.py` shows how a small box is set up, and `python -m tools.thermal check` runs the textbook cases.

## 1. Collect before modelling

- **Official revision** of board and case, from the project's CURRENT.md. Write into a new folder `planning/thermal-rN/`; leave earlier ones as they are.
- **Heat of every part in watts,** from the project's own current calculations. Add up what comes in at the plug, take off what leaves the box
  (sensor, load), and check that the parts add up to it. For a bought module look for a measured current; a typical value from a shop page is
  not one. Heat of a linear regulator is its voltage drop times all the current through it, also the current it passes on to others.
- **Limits:** highest junction temperature from each data sheet, less 25 °C (docs/engineering-standards.md). Note parts that are only specified from
  0 °C, or by the air around them.
- **Junction to board** (ψJB or θJB) from each data sheet. θJA belongs to the maker's test board, not to this one.
- **Room:** the highest and lowest from the requirements. If "70 °C" does not say whether that includes sun, ask or state it as assumed.

Mark everything without a source as assumed, in the code and in the README.

## 2. A hand estimate first

Total watts over outside area times about 10 W/m²K gives the case above the room; add θ times watts for each chip. It takes ten lines, and shows a
wrong unit or a forgotten part before hours go into the model. Keep it as records for `tools/calculations.py`.

Narrow slots: a chimney formula with a discharge factor of 0.6 is far too optimistic when air creeps through 2 to 3 mm slots at a few cm/s. Friction rules
there. On one of our boxes the slots brought under 1 °C, not the 8 °C estimated.

## 3. Model

`tools/thermal/` has the solver and its helpers. It runs on the Mac only and needs numpy. The Mac's own Python has none; use an environment that has it, and do not install anything without permission.

```python
from tools.thermal.grid import Model, lines      # a grid of boxes: where(), fill(), heat(), run(), begin()
from tools.thermal.geometry import solid, copper_raster      # an STL file as boxes; a board's copper as a raster
```

- Lines of the grid go through every face that matters. Three boxes across a slot, two across a wall; 1.5 to 2.5 mm elsewhere, growing outwards.
- **The first box of air at the outer walls is 1 mm:** `lines(fixed, step, grow, walls=(first face, last face))` for each direction. With 2 to 3 mm the heat into the air comes out 6 to
  16 % too high at smooth walls (compared with OpenFOAM), on the unsafe side. `run()` warns if they are wider; do not go on with that warning.
- Leave at least 40 mm of air around the box and 100 mm above, open sides, and put it on a table, unless it is mounted otherwise.
- Board: conductivity along it from its real copper, box by box; through it from the vias. Pins and sockets between boards carry a lot of heat.
- A metal case needs the emissivity of its surface: bare aluminium about 0.1, anodised or painted 0.8 to 0.9.
- For the air above 50 °C pass `air=` with values for that temperature; the default is for 40 °C.

Run `python -m tools.thermal check` once at the start, and again after any change to flow.cpp: eight cases with a known answer, under a minute.

## 4. Run

This is a 16 GB Mac and one of our calculations most likely crashed it. So:

1. One coarse case alone, through `bash tools/guard.sh 2000 600 …`, and note time and memory.
2. Then the variants, at most 4 at once with 2 threads each. A coarse box takes 3 to 7 minutes, so run them in the background and use the time for the README.
3. The cases that carry the answer again on a grid about 1.6 times finer, started from the coarse result with `begin()`.

Variants that nearly always pay off: open on the bench (the user can measure that first), the case as designed, the hottest room, the highest
plausible current, and one for each open design question (slots, metal, a post to the lid, full sun). Sun on a small box can bring more heat than the electronics:
1000 W/m² times its area times 0.3 to 0.9.

For the warm-up give `run()` probes and `warm=` seconds. It tells the user when they may calibrate.

## 5. Believe it only if

| Check | Accept |
|---|---|
| Heat in = heat out (`balance["rest"]`) | within 1 to 2 % |
| Fine grid against coarse | chips within 1 °C |
| Hand estimate against simulation | within its own tolerance, stated beforehand; explain any larger gap |
| Something a person measured on the same or a similar part | look for one, and simulate that person's set-up, not ours |

If a check fails, find the reason. Do not adjust an input until it fits.

For the temperature of each part, and for differences across a precise input (every solder joint is a small thermocouple), solve the board alone on
a 0.25 mm raster with the exchange found around it.

## 6. Report

README.md in the folder, in plain short English, in this order:

1. The answer in one or two sentences, with "a calculation, not a measurement".
2. Table: part, temperature in each set-up, limit.
3. What changes it: one line for each variant. Say which design choices turned out not to matter.
4. What it means for use: warm-up time, warmest room.
5. **A test the user can do on the bench,** with the number to expect and the number that means "stop and tell me".
6. How far to trust it: the checks above, everything assumed, the biggest unknown and what the worst value of it would do.
7. Not covered. How to run it again.

Save the data sheets with `python -m tools.evidence fetch`. Link the folder in CURRENT.md. If a finding contradicts a requirement or an earlier estimate, tell
the user; do not change a released revision.

**Always put it into the project's report too,** in the section "Heat and radio noise", row "Heat": the user reads that page and may never open this folder.

```python
from tools import margins                        # the table: part, its limit, its temperature in each set-up
margins.write("heat.json", "°C", solver="tools.thermal", rows={"U1, chip": (125, {"normal": [103, 112], "fan blocked": [112, 123]})}, case="closed plastic box, 70 x 52 x 32 mm inside", files=[board_file], note="Room 50 °C. …")
from tools.thermal.picture import board          # the picture: the board from above, with the parts named; for the case that matters most
board("heat.svg", t, x_lines, y_lines, {"U1": (40.8, 17.9, 108)}, "Full speed, closed case, room 50 °C")
```

Link the README, `heat.json`, `heat.svg` and the 3D view there. Include every part with little room, the air in the case, and every set-up that breaks a limit; name each part that goes over under "Risks".
`case` is the case you calculated, or "open air". **For open air warn the user, in the report and in the chat:** it holds for the board without a case only; a case keeps the heat in, and
needs a new study before the board goes into one. If the case is only assumed, say that too. A study of a metal case does not hold for the same case in plastic: a case printed to check the fit is
not one to run the electronics in, unless it was calculated as such.
Compare the picture with the board's 3D view: the hot places must lie at the right parts.

**The 3D view shows how the air flows through the case.** Make it when the numbers stand, and link its `index.html` in the row "Heat": the report shows it in the page.

```python
from tools.thermal.view import scene, write      # m: the Model after run(); shell: the name the case has in it; the third value: the name of the part in it
write("view", "Board r1 in its case", [scene("25 °C room", m, {"U1, chip": (62, 125, "U1"), "Air at U3": (41, 60)}, note="Full speed", shell=("case",)), scene("50 °C room", hot, {...}, shell=("case",))])
```

So give every part and the case a name in `fill(..., name="U1")`. Give the same temperatures as in `heat.json`. Look at the page before you link it.
