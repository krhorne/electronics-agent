# Circuit simulation with ngspice

`tools/simulation` validates a schema-v2 circuit by simulation. It uses the
`ngspice.dll` that ships with KiCad 10.0.8 (ngspice-46), driven from Windows
Python through `ctypes`. Nothing is installed. Each corner runs in a fresh worker
process because ngspice keeps one global simulator per process.

## Why the netlist cannot drift from the schematic

The SPICE netlist is generated from the same `circuit.json` that is rendered to
KiCad and independently compared with KiCad's exported netlist. A simulation
specification supplies only models, test fixtures, corners and measurements. It
never restates connectivity: element templates refer to component pins
(`{pin:2}`), and Python substitutes the net each pin is actually connected to.
Every connected pin must be used by the model or listed in `unmodelled_pins`
with a reason. Every physical component must be modelled or listed in
`not_simulated` with a reason.

## Specification

```json
{
  "ground_net": "GND",
  "compatibility": "spice3",
  "parameters": {"VS": 5.0, "R": 1000},
  "models": [{"name": "LEDGEN", "text": ".model LEDGEN D(IS=4.8e-20 N=2 RS=10)",
              "basis": "authored: fitted to Vf = 2.0 V at 3 mA"}],
  "elements": {"D1": {"template": "D{ref} {pin:2} {pin:1} LEDGEN"},
               "R1": {"template": "R{ref} {pin:1} {pin:2} {p:R}"}},
  "not_simulated": {"J1": "Connector; the external supply is fixture VSUP"},
  "fixtures": [{"id": "VSUP", "line": "VSUP {net:VIN_5V} {net:GND} DC {p:VS}",
                "purpose": "External regulated supply"}],
  "corners": [{"name": "nominal"},
              {"name": "max_current", "parameters": {"VS": 5.25, "R": 990}, "temperature_c": 70}],
  "analyses": [{"id": "dc", "type": "op"}],
  "measures": [{"id": "I_LED", "analysis": "dc", "kind": "value", "signal": {"current": "VSUP"},
                "min": 0.0025, "max": 0.0035, "unit": "A", "requirement": "R4 approximately 3 mA"}]
}
```

- **Elements:** resistors, capacitors and inductors whose value is a plain
  engineering number (`1k`, `4k7`, `100nF`) need no template. Anything else
  needs a template. A template starts with the SPICE element letter followed by
  `{ref}` (for example `X{ref}` for a subcircuit).
- **Models:** `text` is model text you wrote, and its `basis` must explain where
  the parameters came from. Write it in short sentences, the source first, and end
  with one that begins "Does not show", for example "Does not show ripple or
  stability.": the report lists these under "What the models cannot show".
  `source_file` names a snapshotted vendor model
  (`sources/03.lib`) supplied with `--evidence`. Results warn whenever they depend
  on authored models. Use `compatibility: "ps"` or `"lt"` for PSpice or LTspice
  syntax.
- **Fixtures:** the sources, loads and stimuli that represent the environment.
  `{net:NAME}` refers to a circuit net.
- **Corners:** override parameters and temperature. Cover nominal, supply
  minimum and maximum, tolerance extremes and temperature extremes
  (docs/engineering-standards.md).
- **Analyses:** `op`; `ac` (`points_per_decade`, `start_hz`, `stop_hz`); `tran`
  (`step_s`, `stop_s`); `noise` (`output` voltage signal, `input_source` fixture,
  frequency range). Python builds the command text. Specifications cannot
  supply ngspice commands.
- **Signals:** `{"voltage": NET, "reference": NET}`, `{"current": FIXTURE}`
  (current leaving the source's + terminal), and
  `{"device": REF, "parameter": "p"}` (for example resistor power).
- **Measurement kinds:**
  - op: `value`
  - tran: `max`, `min`, `final`, `value_at`, `peak_to_peak` (optional
    `from`/`to` window)
  - ac: `gain_db_at`, `phase_deg_at`, `magnitude_at`, `peak_gain_db`, and
    `frequency_at_gain_db` (`level_db`, `relative_to_start`). AC kinds accept an
    optional `relative_to` signal for transfer ratios.
  - noise: `output_noise_vrms`, `input_noise_vrms`, `output_noise_density_at`

  Each measurement needs `min` and/or `max`, a `unit` and the `requirement` it
  verifies. It is judged in every corner, or in the corners it lists.

## Supplies that are off

A source of 0 V is the wrong model of a supply that is switched off: it takes any current and
holds the line at exactly 0 V. The real line floats, and a fault can lift it or pull it below
ground, which the perfect source hides.

- Model it soft: 0 V behind some kilohms, or only the real load and capacitors. Say in `purpose`
  where the value comes from, and try a smaller and a larger one.
- Put each outside fault on with **both signs**, and with the device on, off and half on (one
  supply there, another missing). Measure the dead supplies too, not only the pin.
- For each input, measure what it reads while the supplies come up and go away.
- With a wrong voltage on one pin, measure the others too: two circuits that share a node pass it
  on. Combine each fault with every normal state of the other pins.
- Check every limit of a transistor, also base to emitter the wrong way round (often only 5 V).
  The usual SPICE model has no breakdown there and shows a voltage the real part never survives.

## Safety of model-authored text

Only element lines and the `.model`, `.subckt`/`.ends`, `.param` and `.func`
directives are accepted. `.control`, `.include`, `.lib`, `shell` and every other
directive are rejected. ngspice reports some failures only on stderr; the
runner treats those messages as corner failures instead of trusting the status
code.

## Running

```powershell
python -m tools.simulation run circuit.json simulation.json --output build\sim-led1
python -m tools.simulation run circuit.json simulation.json --output build\sim-my-device `
    --sheets sheets.json --symbol-lib projects\my_device\schematic_r1\source\libraries `
    --footprint-lib projects\my_device\schematic_r1\source\footprints `
    --source sources/03.lib=evidence\opa192.lib
```

`--symbol-lib` and `--footprint-lib` name folders with the project's own libraries
(`.kicad_sym` files, `.pretty` folders). They are searched before the installed ones.

The output keeps each corner's `.cir` netlist, the worker request, the raw
vectors, the ngspice log and `results.json` with SHA-256 hashes. The exit status
is non-zero if any corner fails or any measurement is out of bounds.

## Hand calculations and simulation

A structured calculation can name a simulated measurement:
`"check_against": {"measure": "I_LED", "corner": "max_current", "tolerance_rel": 0.15}`.
`tools/calculations.py` checks the arithmetic and then requires agreement with
the simulated value. Choose the tolerance to reflect the known difference
between the hand model and the simulation model (for example, an ideal-Vf hand
model compared with an exponential diode model), and say why in the
calculation's description.

## Limits

- A simulation proves the circuit only as far as its models represent the
  parts. Authored models, ideal sources and excluded components limit the claim.
  Reviewers must challenge them.
- Analog behavioural, mixed-signal and digital code models (`.cm`) are not
  enabled. Monte Carlo is not implemented; use explicit worst-case corners.
- Simulation does not replace datasheet verification, physical layout
  parasitics, EMC testing or hardware measurement.
