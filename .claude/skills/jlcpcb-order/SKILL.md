---
name: jlcpcb-order
description: Prepare, check and explain a JLCPCB order with assembly for a KiCad board - finding their part numbers and stock, swapping in their own resistors and capacitors, Gerbers, BOM and CPL with the right rotations, tooling holes, page settings, checking the preview from screenshots, cost, and what to solder by hand. Use it whenever the user mentions JLCPCB, JLC, LCSC, a C-number, PCB assembly, a BOM or placement (CPL) file, missing or out-of-stock parts for assembly, or wants to order a board or know what it costs, even if they only say "make the order files" or show a screenshot of the order page. For PCBWay use tools.pcb.pcbway instead.
argument-hint: <project or board revision> [what is asked]
---

# JLCPCB order with assembly

Subject: $ARGUMENTS

A wrong file costs money and weeks, and most errors here look right on screen: a chip turned by 90°, a capacitor of the right value for the wrong voltage, a mask opening where nothing
is fitted. The files are therefore made by a program, checked by a second one that shares nothing with it, and looked at by another AI.

**You never upload, order, pay or log in.** The user does that. You prepare the files and tell them what to choose and what to look for.

This repository holds no finished order as an example. `tests/data/jlcpcb/small.json` shows the form of the input, with invented parts.

## 1. Before you start

- The board is the official one in CURRENT.md, has passed DRC, and has been reviewed (`pcb-review`; before the first order by another AI, or by the reviewer the user chose because no other AI is available).
- New folders: `planning/jlcpcb-rN/` for the inputs, `jlcpcb_rN/` for the order. An ordered folder is never changed.
- Read JLCPCB's current rules again (assembly capabilities, tooling holes, options) and note the date. They change. The figures in the tool are from 2026-12-25 and 2026-12-27.
- Choose the assembly type, and write it into `order.json` as `"assembly"`:

| | Economic | Standard |
|---|---|---|
| Parts to the board's edge | 2.5 mm | rails take care of it; our limit then is 0.3 mm |
| Tooling holes, alignment marks | 2 or 3 holes of 1.152 mm in our board | JLCPCB puts them into its rails |
| Fees (2026-12-27) | $8.18 + $1.53, and $3.07 for each "extended" kind | $25.56 + $8.21, and $1.53 for each kind, also basic ones |
| Take it for | a small board with mostly basic parts | about 16 rare kinds or more, parts near the edge |

## 2. Parts

```
python -m tools.pcb.jlcpcb search "CL21B224KBFNNNE"          # also by words: "220nF 50V X7R 0805"
python -m tools.pcb.jlcpcb library planning/jlcpcb-rN/parts.csv planning/jlcpcb-rN/library.json
```

`parts.csv` has a row for each value: `Value,JLCPCB,Manufacturer,Part number,Must say`. Put into "Must say" everything the circuit depends on (value, voltage, dielectric, tolerance, power), so that a wrong row fails.

- **Resistors and capacitors: take JLCPCB's own,** preferably "basic" or "preferred": they cost no loading fee (about $3 for each other kind). The value alone is not enough. Voltage, dielectric, tolerance,
  temperature coefficient and case must be the same or better. For ceramic capacitors compare what is **left** at the working voltage, cold and aged, from the maker's curve, not the printed value.
- **Chips and anything with a data sheet of its own: exactly the part of the schematic.** Another suffix can be another package or grade. A different chip is a change of the design, not of the order: ask.
- **Not in stock:** first other suffixes of the same part, then JLCPCB's Global Sourcing (it buys the part for your account: about 2 to 4 weeks, cannot be cancelled), then solder by hand, then another assembler;
  a new part last. In `parts.csv` leave the C-number empty (or give it, if there is one without stock) and name under "Drawing" a stocked part in the same package. The report lists all parts with too little stock.
- **Two parts with the same value** (a 10 kΩ of 1 % and one of 0.1 %): name the project's own parts list as `"bom"` in `order.json` and use the column "Schematic part" instead of "Value". The check then also compares size, tolerance,
  drift, voltage, dielectric and power (if the list names it) of every replaced resistor and capacitor with that list.
- The server with the drawings refuses quick repeated requests (403). The tool keeps each drawing and pauses; if it is refused, wait some minutes and run it again.
- Look at the stock against what is needed with some reserve, and tell the user which are thin. The index is a third party's copy, a day old; JLCPCB's page decides.
- Never invent a C-number. Each one comes from the search, and `library` compares it with two sources.

## 3. Board rules for assembly

Write `order.json` (fields: `python -m tools.pcb.jlcpcb --help`; example: `tests/data/jlcpcb/small.json`), then:

```
python -m tools.pcb.jlcpcb board planning/jlcpcb-rN/order.json
```

DRC knows none of these: two tooling holes of 1.152 mm without plating in opposite corners (or JLCPCB drills its own where it likes), bodies 2.5 mm from the edge (both only for Economic), no via hole in a solder pad.
With Standard, tell them in the order's remark where the rails may be joined to the board: not beside ceramic capacitors, which crack when the rail is broken off. A problem here means a new board revision, not a changed order file.

## 4. Make the files, check them

```
python -m tools.pcb.jlcpcb files planning/jlcpcb-rN/order.json jlcpcb_rN
python -m tools.pcb.jlcpcb_check planning/jlcpcb-rN/order.json jlcpcb_rN
```

- The rotation is found by laying JLCPCB's own drawing on our pads. Do not correct it by hand, and do not use KiCad's angle: they differ for many chips.
- JLCPCB counts from half way between the outermost pad centres (true in all 63 drawings we compared). For parts with one big pad (DPAK, PowerPAK) that is not the middle of the body: name them in the README and in the remark, and have the user look at them in the preview.
- The report must say `gerbers_against_board: passed true`. The files are read with gerbonara, or, where that is not installed, with our own `tools/pcb/gerber_read.py`, which also compares mask, paste and print.
- The check must find all planted faults. `problems` must be empty; for a chip with an odd pin name use `pin_aliases`, after looking it up in the data sheet.
- Open the drawing, and compare pin 1 of every chip with its data sheet by eye. If JLCPCB's drawing itself is wrong, both programs believe it.
- Then the review by another AI (or the reviewer the user chose, see above), with the hashes of the board and the three files.

## 5. README of the order folder

It is for the user, at the order page, perhaps for the first time. In this order:

1. The three files and where each goes. Do not open and save the lists in a spreadsheet: it changes them.
2. **Settings** as a table, with the page's own words. Easily missed: number of boards that get parts (not all of them), top side, "Tooling Holes Added by Customer" (not the similar "Edge Rail/ Fiducials …"), Confirm parts placement, electrical test, no stencil.
3. **What to see in the preview before paying:** number of parts and lines, places that must be empty, pin 1 of each chip with its corner in words, bands of diodes, no replacement parts.
4. What to solder by hand, in order, with the part number to buy, and how to find pin 1. Say where a part also fits the wrong way round.
5. What differs from the schematic (makers, thinner inner copper) and what that does.
6. Cost: parts, fees, what is not in it, with the date.

## 6. While they order

They may send screenshots. Compare them with the drawing part by part, count, and read every part number; say what you could **not** see. JLCPCB draws some chips turned in its preview and corrects them later: go by pin 1, not by the angle. If a part is out of stock, stop and think again about step 2; do not accept a replacement the page offers.

After the order: write in CURRENT.md and the README that it is ordered, with the date, and leave the folder untouched. List what else has to be bought elsewhere. JLCPCB may ask by e-mail about placement: help to answer from the drawing.
