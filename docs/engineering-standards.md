
# Electronics Engineering Standards

## Engineering Responsibility

The AI agent acts as the lead electrical engineering
designer for this project.

It is responsible for engineering reasoning,
architecture, component selection, circuit topology,
calculations, and interpreting validation results.

Python and KiCad are execution and verification tools.

Human review remains required for final engineering
approval, safety and manufacturing decisions.

## Engineering Workflow

For each new device. AGENTS.md, "Design workflow", has the
same order with the commands and the three stops at which
you wait for the user.

1. Interpret the user's requirements.
2. Identify critical missing information, ask the user,
   and wait for the answers.
3. Define electrical and functional specifications.
4. Propose and compare architectures.
5. Select candidate components.
6. Obtain and review manufacturer datasheets.
7. Verify component ratings, pinouts and packages.
8. Calculate voltage, current, power and tolerances
   as structured calculations (see below).
9. Simulate the circuit with ngspice across corners
   and compare the results with the hand calculations.
10. Create a structured engineering plan.
11. Explain engineering decisions and uncertainties.
12. Obtain an independent review by a second engineer.
13. Obtain approval before native design generation.
14. Generate a KiCad schematic.
15. Run ERC and verify the exported netlist.
16. Generate and place PCB footprints.
17. Route copper ("Routing" below).
18. Run DRC and independent connectivity checks.
19. Request manual inspection of new design revisions.
20. Where the board has a processor: write its program,
    compile it, test it against a model of the board and
    have it reviewed ("Firmware" below).
21. Prepare manufacturing documentation only
    after the required reviews.

## Engineering Decision Rules

- Do not invent component specifications.
- Do not invent datasheet information.
- Do not assume an ERC pass proves electrical function.
- Do not assume a DRC pass proves manufacturability.
- Verify real component pin assignments.
- Check component voltage and current ratings.
- Account for operating temperature and tolerances.
- Consider grounding, noise, EMC and signal integrity.
- Consider power integrity and thermal constraints.
- Record assumptions and unresolved risks.
- Compare alternatives for significant decisions.
- Never silently simplify user requirements.
- Ground every decision in a stated principle: circuit
  laws, device equations, datasheet limits, stability,
  noise, thermal resistance or the rules below.

## Default Derating Policy

Default policy adopted by the agents until the user
changes it. Apply at the worst-case corner (maximum
ambient, supply and tolerance extremes). Use the
manufacturer's own derating curve where it is stricter.

| Part | Stress | Limit |
|---|---|---|
| Resistor | Power | ≤ 50% of rating at max ambient |
| Resistor | Voltage | ≤ 80% of rated working voltage |
| Ceramic capacitor, X5R/X7R | DC voltage | ≤ 50% of rating; size with DC-bias-derated capacitance |
| Ceramic capacitor, C0G/NP0 | DC voltage | ≤ 80% of rating |
| Aluminium electrolytic / polymer | Voltage | ≤ 80% of rating; check ripple current and life at temperature |
| Solid tantalum (MnO2) | Voltage | ≤ 50% of rating |
| Diode, MOSFET, BJT | Voltage | ≤ 80% of absolute maximum |
| Diode, MOSFET, BJT | Continuous current | ≤ 75% of rating at operating temperature |
| Any semiconductor | Junction temperature | ≤ Tj(max) − 25 °C, calculated as Ta(max) + P × θJA |
| Integrated circuit | Supply, inputs, outputs | Within recommended operating conditions at every corner (never design to absolute maximum) |
| Connector contact | Current | ≤ 70% of rated contact current |

## Design-Practice Rules

- Every IC supply pin has local decoupling to its
  reference, per the datasheet (default 100 nF close
  to the pin plus bulk capacitance per rail).
- Unused inputs are tied to a defined level per the
  datasheet; they never float. Unused op-amp sections
  are configured as a follower with a defined input.
- Open-drain/open-collector nets have a pull-up sized
  for rise time and sink current.
- Enable, reset and chip-select pins have a defined
  default state during power-up and reset.
- **An input from outside:** write down what it reads with
  a broken cable, a missing plug and a dead supply. Choose
  the circuit so that this is the harmless reading, or one
  that no healthy sensor gives.
- **Channels that share copper disturb each other:** one
  reference, midpoint or return line for several channels
  carries the current of all. Ask the user how much
  crosstalk is allowed (suggest -80 dB, 1 mV of 10 V; own
  choice), calculate it from the resistance of the shared
  piece, and give each channel its own tap.
- Feedback amplifiers and regulators are stable with
  their actual load: phase margin ≥ 45° (60° preferred),
  shown by simulation or vendor stability data.
- External connectors consider reverse polarity,
  overvoltage, ESD and cable transients; record the
  decision either way ("Circuit Protection").
- State power-up/power-down sequencing and inrush
  behaviour when there is more than one rail
  ("Several Supplies on One Board").
- **Loads that at times draw more than their rated
  current:** motors, fans, coils, lamps, large capacitors.
  State the current while the load starts, runs and is
  blocked, and for how long. Check the converter's limit,
  the fuse at its highest temperature, the supply, the
  copper and the heat with each. If a fuse or a limit
  acts, say what still works: a warning that hangs on the
  same supply is lost with it. If the load is unknown,
  assume a figure, say that it is assumed, and measure it
  on the first board.
- **A clock line has a series resistor at its source,**
  or a calculation that shows it needs none. The resistor
  and the driver's own output resistance together match
  the line. Take the output resistance from the data
  sheet's curves, not from a rule of thumb: a strong
  driver rings, and a clock that dips on its way up can
  count twice. A line that branches gets one resistor for
  each branch. Check that the resistor still leaves enough
  time at the receiver, with the slowest parts and the
  real cable.

## Circuit Protection

For every pin that a cable, a plug or a hand can reach.
Decide each point while the schematic is drawn, and write
down the decision. "Nothing, because ..." is a decision;
silence is not. Numbers marked "own choice" have no
source but our judgement.

`python -m tools.schematic.protection <netlist>` makes the
table of the pins and finds the open points. It asks the
user what the drawing cannot say (`--ask` in a terminal,
`--questions` for the chat). Keep the answers in
`planning/protection-rN/protection.json`. Never answer for
the user: an answer comes from them or from an approved
requirement, a limit from a data sheet.

1. **A table of the pins:** normal voltage, highest
   voltage by mistake, protection part, first chip and
   what that chip survives.
2. **Surge diode, working voltage:** at least the highest
   normal voltage with its tolerance. Its leakage at the
   highest temperature, times the source's resistance,
   belongs in the error sum. Most data sheets give it only
   at 25 °C: measure it, or leave a wide margin.
3. **Surge diode, clamping voltage:** at the surge current,
   not the working voltage. What is above the chip's limit
   must drop over a series resistor that keeps the current
   below the chip's data sheet limit.
4. **Order in the copper:** connector, surge diode, series
   resistor, chip. The surge goes to ground at the
   connector, through two vias.
5. **A source on a switched-off board:** the chip then
   survives only the current, not the voltage. Calculate
   it for each pin, with both signs, and check whether it
   lifts the dead supplies or pulls them below ground, and
   whether the chip starts properly afterwards. A dead
   supply is not a perfect 0 V (docs/simulation.md,
   "Supplies that are off").
6. **Supply input:** turned round, too high, plugged in
   live. A cable and ceramic capacitors can swing up to
   twice the supply; compare every part on that line, or
   simulate it. A fuse or a current limit opens before the
   wire, the plug or the copper is too hot.
7. **Supplies that leave the board:** shorted to ground and
   to each neighbouring pin, for hours, at the highest
   temperature. Also what happens if voltage comes back in.
8. **Wrong plug:** turned round, one pin beside, or in the
   neighbour's socket. Best is a plug that fits one way.
9. **Long cables** (more than 10 m, own choice), vehicles
   and outdoors: name the surge standard that counts, or
   write that none was asked for.
10. **Tests:** the worst case that is allowed becomes a
    test, among the last ones, on a second board if there
    is one.

A protection part can cost accuracy or speed: leakage,
capacitance on a fast line, noise of a series resistor.
State that beside its benefit.

## Several Supplies on One Board

A chip whose supply is missing survives little: often no
input may be more than 0.3 to 0.6 V above its supply. This
happens in ordinary use, whenever USB is plugged in before
the main supply, or another device is switched on first.

1. **List every line that joins two chips with different
   supplies,** also enable, reset, sleep, data and
   measuring lines, and pull-up resistors that end at
   another supply.
2. **Look at each line in four cases:** either supply
   missing, either one arriving later, even by a
   millisecond, one falling faster than the other, and one
   failed for good. Write down the voltage and the current
   at the pin, and the data sheet's limit for both.
3. **A chip's inner diode is not a protection part** unless
   the data sheet allows a current through it. If it does,
   a series resistor keeps the current below that limit.
4. **Regulators too:** what flows back when the input goes
   away and the output capacitors are still full?
5. **Coils and motors push energy back** when they are
   switched off. Calculate how high the supply rises with
   the largest coil, the highest current and the smallest
   capacitance, and compare every part on that line.
6. **Remedies:** a switch that opens only while the chip's
   own supply is there, a buffer made for inputs above its
   supply, or a series resistor. Then go through the list
   again: a remedy brings its own delays.
7. **What does each input read while the supplies come and
   go?** A wrong value there looks like a real one. State
   for how long the program or the FPGA must ignore it.

## Calculations

Calculations are structured records: id, description,
principle, numeric inputs (SI units), an arithmetic
expression, the claimed result and unit. Python
re-evaluates every expression; a wrong result blocks
the design. Prose-only calculations cannot be verified
and are not accepted by the coordinator.

**A worst case is made of guaranteed limits.** Take the
minimum or maximum column of the data sheet, at the
current, the voltage and the temperature that apply.

- A typical value, or one read from a curve, is an
  estimate. Say so, and name the test that will measure it.
- An average is not a limit: a drift in ppm/K, given over
  the whole temperature range, can be much steeper in part
  of it. Then the change over the whole range counts.
- Read the conditions beside the value. A limit given at
  25 °C, or at another current, does not hold for yours.
  Choose a circuit that does not depend on it, or name it
  as a risk.
- If the data sheet gives no limit, write that down
  instead of a number.

## Simulation Validation

Every numeric requirement (voltage, current, gain,
bandwidth, noise, timing, power, stress against the
derating policy) is verified by an ngspice measurement
with explicit acceptance bounds.

- Corners include nominal, supply minimum and maximum,
  component tolerance extremes in the worst-case
  direction, and the minimum and maximum operating
  temperature. State when a model has no meaningful
  temperature dependence.
- Analyses fit the circuit: operating point and part
  stress for every design; AC response for filters and
  amplifiers; stability (phase margin or step overshoot)
  for feedback loops; transient for start-up, steps and
  switching; noise for measurement chains.
- Prefer manufacturer SPICE models. Authored models
  state their basis (fitted datasheet points or a
  textbook device equation). Results are proven only
  within what the model represents; never present an
  authored model's result as manufacturer-validated.
- Key hand calculations name the matching measurement;
  hand analysis and simulation must agree within a
  stated tolerance. A disagreement is resolved, never
  waived, and the tolerance not widened. Find the state
  that the hand formula leaves out, such as a transistor
  of low gain that is not fully on, and calculate that
  one by hand too.
- Every physical component is either modelled or
  listed as not simulated with a reason.
- Simulation complements datasheet verification and
  hardware testing; it does not replace them.

## Faults and First Switch-On

A design that works when every part is good can still
destroy a sensor when one part is not.

- Simulate each regulator with its feedback open, its
  set resistor open and shorted, and its output shorted.
  State the highest voltage that reaches the sensor, the
  converter and the user's equipment.
- Simulate supplies that arrive in the wrong order, one
  supply missing, and a reversed or too high input.
- Take a diode's or transistor's threshold at its
  minimum, typical and maximum in each of these cases.
- Turn the worst cases into tests for the first
  switch-on, with a value and a limit at which to switch
  off. A resistor stands in for the sensor until they
  have passed.

Review a test instruction like a circuit. A wrong one
destroys the board it was written for.

1. **Order:** look at the parts and their direction; then
   measure every supply for shorts, to ground and to each
   other, without power; then switch on with a current
   limit and without bought modules or sensors; then
   measure. Tests that stress the board, such as shorts,
   plugging in live and heat, come last or on a second
   board.
2. **Each test does two things:** a good board passes, with
   every tolerance and with what else is connected, and the
   fault it looks for fails. Calculate both values, and
   write down the one to expect and the one to stop at.
3. **Say where the probe goes, and its ground.** Each step
   can be done as written: the place can be reached with
   everything mounted that is mounted by then. The ground
   of an oscilloscope and of a PC is usually joined to
   earth and to each other: with a reversed supply, or
   across an isolation gap, it is a short circuit. Do not
   send anyone to a fine pin whose neighbour is at a
   dangerous voltage; name a test point or a large pad.
4. **The probe loads the circuit.** Use a 10x probe, and
   none at the input of an amplifier or a crystal.
5. **Say when the supply is off,** when it may come back,
   and how long the capacitors take to empty.
6. **Name the instruments,** and what to do without them.

## Firmware

For every program that drives a board. It is part of the
design and gets the same review.

1. **Write down the safe state** of each output, and what
   the hardware does while the processor starts, restarts
   or hangs. What can heat, move or destroy something is
   switched off by hardware when the program stops. For
   some outputs the safe state is on, such as a cooling
   fan: then hardware switches them on.
2. **For each input, list the faults:** missing, stuck low
   or high, frozen, out of range, out of date. A missing
   reading is a fault, never a zero and never "all is
   well". Two readings from the same converter are not
   independent.
3. **Nothing starts by itself** after a fault, a restart or
   a supply that came back. The request must first have
   been at zero, for long enough to be believed. Exception:
   an output whose safe state is on. It may start again by
   itself, with a pause between the attempts and a warning
   to the user. Write down what a person who touches it at
   that moment can suffer.
4. **Everything that permits an output runs out by
   itself** when the task that renews it stops.
5. **Read the maker's list of errors** (errata) of the
   processor for every pin and every unit that is used, the
   whole list.
6. **Several tasks or processor cores:** for each value that
   they share, say who writes it, and what happens if it
   changes between two lines of the reader.
7. **Measured and stored values:** an interrupted
   measurement stores nothing. A changed part does not run
   on the values of the old one.
8. **Test against a model of the board** that also has the
   faults of rule 2, supplies that dip, and tasks that
   interrupt each other. A model that is too kind passes a
   bad program: write down what it leaves out.
9. **Test the tests:** put one mistake after the other into
   a copy of the program; each must be noticed. The test
   for a corrected fault fails with the old program and
   passes with the new one.
10. **Say what was never tried on the real processor.** Find
    the first things to measure there before a load is
    connected.
11. **A device without a screen shows that it lives.** A
    lamp that is simply on stays on when the program hangs:
    let it change with each value really measured or saved.
    Tell states apart by rhythm, not by colour alone.

## Design Generation

Use the existing Python/KiCad automation framework.

Before generating a design:
- Read the implemented tool capabilities.
- Check whether the requested topology is supported.
- Preserve existing validated designs.
- Never fabricate successful test results.
- Never bypass engineering approval gates.

When a requested circuit exceeds current tool
capabilities, propose an extension to the tools
instead of changing the design requirements.

## Board Layout and Finished Boards

ERC and DRC pass with the faults below. Check them on
every routed board, and again on the order files.

- **Supplies:** follow the copper from each source to its
  capacitor and on to the chip's pin. Being on the same
  net is not enough: the capacitor belongs in the path,
  close to the pin.
- **The maker's layout page:** before the board review,
  compare every chip with the layout section of its own
  data sheet, not that of a sister part. A table in the
  board's README: what the maker asks, what the board has
  (in mm), followed or not, and what a difference costs.
  Neither DRC nor the rules below replace it.
- **Vias:** open each via in turn and list what is cut off
  (`python -m tools.pcb.route_review`, which also lists gaps
  in the return paths). Two vias for
  supplies, for the feedback and set pins of regulators,
  for their ground pins and for the ground of protection
  parts. Where one via stays, write down what happens
  when it is open: no protection, feedback or measuring
  line may fail unnoticed. If the board has its own check
  for this, plant a fault to prove that it sees it.
- **Dead ends:** take out tracks that lead nowhere. KiCad
  only warns about them; they are small antennas, or the
  rest of a connection that is missing.
- **Bending:** ceramic capacitors stand away from screws,
  from plugs that are pushed hard and from edges that are
  broken off. They crack, often into a short circuit.
- **Direction:** follow diodes, polarised capacitors and
  pin 1 through the datasheet, the symbol, the footprint,
  the print on the board, the placement file and the
  assembly drawing. Each step can turn a part round.
- **The factory's limits:** KiCad checks the board's own
  rules, which can be looser than the factory's. For
  PCBWay, holes stand at least 0.28 mm apart, edge to
  edge (`python -m tools.pcb.pcbway holes`). If parts or
  copper stand close to the edge, have the user ask the
  factory about the distance before the order. Never loosen
  a board rule to make a check pass.
- **Order files:** read the finished Gerber and drill
  files with another program and compare them with the
  checked board (`python -m tools.pcb.gerber_check`, or
  without its two libraries `tools/pcb/gerber_compare.py`
  in KiCad's own Python, which also compares solder mask,
  paste and print).
  Compare the parts list and the placement file with the
  board, including the places that stay empty. Parts that
  are soldered by hand and holes for wires do not belong in
  the placement file. A ring of solder paste is drawn as
  several arcs: the middle of a closed ring falls out of
  the stencil.
- **Heat:** calculate each hot part at the highest air
  temperature with the copper it really has, and name the
  test that will measure it.
- **3D heat simulation:** required for every board that
  works in a closed case, before the board is ordered.
  With the real case, the highest air
  temperature of the requirements, and air flow, conduction
  and radiation: the `thermal-sim` skill. A new board or
  case that changes the heat, the copper or the openings
  needs a new run. A board in open air needs only the
  calculation above; warn the user that it holds without
  a case only, and that a case needs a new study. The
  simulation does not replace the
  measurement on the first board.
- **Radio noise estimate:** required for every board with a
  switching converter, a fast clock or a cable that leaves
  the case, before the board is ordered. With all its
  cables, at the lengths the user will have: the `emi-sim`
  skill. Look at both directions: what the board sends out,
  and what a radio nearby does to its measurement. A new
  board that changes a converter, a clock, a cable or the
  ground needs a new run. It is an estimate, about ±10 dB
  at best: it compares versions and finds weak places. It
  never shows that a board passes a test, so do not say so.

### Layout Rules

For every new board, from placing the first part on.
**The board's README names
each rule the board breaks, and why.** Boards that are
already released stay as they are.

1. **No signal crosses a gap in the ground.** Do not split
   the ground at all, except for isolation. If a line must
   cross, put a capacitor of at most 1 µF over the gap
   beside it (TI SPRAAR7J p7), never over an isolation gap.
2. **Decoupling capacitors stand at the supply pin:**
   within about 2 mm, on the same side, the smallest
   nearest, with their own ground via. The current passes
   the capacitor first, then the pin
   (`python -m tools.pcb.decoupling` measures the track
   from each pin to its capacitor). Where a divider feeds
   a measuring pin, its lower resistor and its capacitor
   stand at that pin too.
3. **No copper under or beside an antenna,** on any layer.
   The keep-out in the module maker's drawing counts, for
   parts and cables too. A metal case blocks an antenna.
4. **Power traces fit their current:** heat, voltage loss,
   vias, and the way back through ground
   (`python -m tools.pcb.currents`).
5. **Differential pairs** run side by side over unbroken
   ground. USB and Ethernet: the table in the next
   section. Measuring pairs: same layers, same
   surroundings; their length hardly matters.
6. **The loop of a switching converter is as small as
   possible:** input capacitor, switch and diode close
   together on one layer, by the maker's recommended
   layout. The switch node is small, the feedback line
   far from it. Charge pumps too: their capacitors stand
   at the pins.
7. **Stitching vias join the ground layers:** a ground via
   within 2 mm of each fast line's layer change (TI allows
   5 mm), and no place farther than 7 mm from one (a
   twentieth of a wavelength at 1 GHz, our own choice). A
   row along the edge helps only at very high frequencies.
   Never across an isolation gap.
8. **Fast lines stay 2.3 mm inside the edge,** over
   unbroken ground (TI's figure for fast pairs, SPRAAR7J
   p9). Fast means a steep edge, not a high clock rate.
9. **Every hot part has a way for its heat:** copper, vias
   and air, calculated before the layout. Keep the heat
   away from precision parts.
10. **Test points on every supply, on ground and on data
    lines,** ground close to each. A pin through the board
    counts. On a data line they sit in the line, not on a
    branch. None on USB or Ethernet pairs, nor on quiet
    points such as amplifier inputs, references and
    crystals.
11. **No via in a solder pad:** put it beside the pad, with
    solder mask between, and join it by a short trace.
    Exceptions: the heat pad under a chip, which needs
    vias as in the maker's drawing (rule 9), and vias that
    the factory fills and caps, ordered as such.

`python -m tools.pcb.route_review` measures rules 1, 2, 5,
7, 8, 10 and 11 and lists heat pads without vias. Rules 3
and 6 need a look at the board beside the maker's drawing,
rule 9 a calculation.

### Routing

Freerouting first, our own router
(`tools/routing/negotiate.cpp`) after it. This holds for new boards and for new routing of a board.
Released boards keep their copper.

1. **Draw the critical copper first,** by script or by
   hand: measuring path, power, converter loops, clocks,
   USB and Ethernet pairs. No router decides these. Both
   routers get them locked. Before a long run look for pads
   that are walled in, and for vias whose only place lies
   under a part: no search finds a way there.
2. **Write the board's rules down** in `rules.json`: the
   layers a net class may use, the distance between
   classes, the ground layers. KiCad's export to
   Freerouting leaves these out.
3. **Run** `python -m tools.routing.auto BOARD NEW_FOLDER
   --rules rules.json --check "..."`. Give the board's own
   check with `--check` if it has one. The tool sets the
   ground vias, runs Freerouting, and starts our router
   only if that board does not pass KiCad's check and the
   board's own.
4. **Name the router in the board's README,** and keep
   `report.json` with the board. It lists what each router
   lacked.
5. **Widths come from the net classes.** Set each class to
   the width its remaining lines need, by their current.
   On one of our boards Freerouting finished with 0.4 mm
   for the supplies and left one line open with 0.5 mm.
6. **If neither passes,** give the routers less to decide:
   draw more by hand, move parts, or write a job for
   negotiate.cpp made for the board, in the form that
   `tools/routing/auto_worker.py` writes. Never loosen a rule to get a pass.
7. **If a few places stay open,** more search rarely helps:
   - always the same places: free the locked tracks beside
     them, and lift spare ground copper (second ways, extra
     vias); put it back afterwards;
   - at chips with fine pitch: a grid much coarser than the
     allowed distance wastes the room between the pins;
   - a few hundredths of a millimetre too close: shift the
     via or the corner by hand.
   Each of these shifts leaves a kink: step 8 follows.
8. **Keep the lines straight, and tidy up at the end.** A
   router that works in small steps and pushes finished
   lines aside leaves a board full of short, crooked
   pieces. It passes every distance check, but it is hard
   to read, to review and to change by hand.
   - Before: place the parts so that few lines cross.
     Detours start there.
   - While routing: a price on every bend, and lines that
     run side by side are moved together, as a bundle.
   - After the last line is in: pull each line tight, join
     the pieces, use only 45 and 90 degrees. Critical
     copper from step 1 stays locked. Vias stay.
   - Keep a change only if KiCad's check, the board's own
     checks and the limits for pairs and crosstalk still
     pass. A kink that is needed between two pins stays.
   - Count before and after: pieces shorter than 0.5 mm,
     and pieces that are not on a multiple of 45 degrees.
     Write both numbers in the board's README and look at
     the worst places in a picture, before the user sees
     the board.
   Do this before the board is reviewed and approved. A
   released board keeps its copper; tidying it is a new
   revision with all its checks. Crooked lines alone are no
   electrical fault: say so, and say what they cost.

Our router needs four layers with the ground on layer 2,
all surface parts on top and vias of 0.6 mm. It tries to
keep the distance between classes, Freerouting has to.
Neither knows isolation gaps unless the board's KiCad
rules or keep-outs hold them: on an isolated board use a
job made for it. A board that passes still needs the
review by `pcb-review`.

### USB and Ethernet Lines

For every board that carries USB or Ethernet data. The
limits are TI's, read in the originals on 2026-12-26:
[SPRAAR7J](https://www.ti.com/lit/an/spraar7j/spraar7j.pdf)
table A-1 for USB,
[SNLA387](https://www.ti.com/lit/an/snla387/snla387.pdf)
p2-3 and the DP83826 data sheet (SNLS647) for Ethernet.
A chip's own data sheet goes before them.

| | USB 2.0 | Ethernet 100 Mbit | Processor to network chip (RMII) |
|---|---|---|---|
| Impedance | 90 Ω ±10 % between the two | 100 Ω ±10 % between the two | 50 Ω ±10 % to ground |
| Length difference | 1 mm in a pair (TI: 1.27) | 1 mm in a pair (TI: 1.27; at 1 Gbit 0.5) | 1.27 mm among the transmit lines, the same among the receive lines |
| Length | 305 mm | 51 mm from chip to transformer | 152 mm, better under 51 mm |
| Vias in each line | at most 4, the same in both | none | as few as possible |
| Other lines | 0.76 mm away, clocks 1.27 mm | 0.76 mm away, also from the other pair | 3 trace widths to ground beside it |

- **The 1 mm is our own choice.** It is easy to keep. A
  gap in the ground or a wrong width does more harm than
  a millimetre.
- **RMII clock:** keep the 50 MHz clock as long as the
  data lines. This is advice from TI's forum; the data
  sheets only speak of the data lines.
- **Ground:** unbroken on the next layer under the whole
  pair. Only under the transformer there is no metal, on
  no layer. Beside an Ethernet pair, ground on the same
  layer stays 3 trace widths away.
- **No stubs and no test points** on the pair. Protection
  parts and resistors sit in the line, not on a branch.
  The two lines run side by side; pieces apart at the
  pins stay under 5 mm together.
- **Trace width and gap** are calculated from the layers
  of the factory that will make the board, never copied
  from another board. Put those layers into the board
  file, with thickness and epsilon_r, and order
  controlled impedance.
- **Names:** end the two nets in `_P` and `_N` or in `+`
  and `-`, for example `USB_D_P`, `ETH_TX_P`. KiCad
  does not see `USB_DP`/`USB_DM`, a suffix such as
  `USB_DP_C` or its own `Net-(U3-D+)` as a pair and says
  nothing.
- **In KiCad:** copy these rules into the board's
  `.kicad_dru` and set width and gap in the net class.
  Change the names if the nets are called differently.

```lisp
(version 1)
(rule "USB and Ethernet: length in a pair"
  (constraint skew (max 1mm) (within_diff_pairs))
  (condition "A.inDiffPair('*USB*') || A.inDiffPair('*ETH*')"))
(rule "USB and Ethernet: side by side"
  (constraint diff_pair_uncoupled (max 5mm))
  (condition "A.inDiffPair('*USB*') || A.inDiffPair('*ETH*')"))
(rule "USB: vias"
  (constraint via_count (max 4))
  (condition "A.inDiffPair('*USB*')"))
(rule "Ethernet: vias"
  (constraint via_count (max 0))
  (condition "A.inDiffPair('*ETH*')"))
```

- **Afterwards** run `python -m tools.pcb.route_review`.
  It checks every pair against this table, impedance
  included, and names lines whose partner is missing. It
  does not check the RMII lines, nor the larger distance
  to clocks: compare the RMII lengths in its list `nets`
  by hand.

## Engineering Documentation

Maintain an engineering-review.md for each project. It
holds the details; `REPORT.md` is the short page for the
user (AGENTS.md, "Reporting").

Include:
- Requirements
- Proposed architecture
- Component selections and alternatives
- Datasheet evidence
- Engineering calculations
- Electrical connections and pin assignments
- PCB design constraints
- Verification results
- Unresolved engineering risks
- Human approvals

## Safety and Release

Do not modify approved design revisions silently.

Do not disable or downgrade ERC/DRC checks to
manufacture a passing result.

Do not order components, submit PCBs, or release
fabrication files without explicit user approval.

Keep engineering decisions traceable to evidence.
