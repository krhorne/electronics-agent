# Simulation r1

Made on 2026-12-27, after the board, to show what a simulation adds to the report. It does not change the design.

- **What was simulated:** the circuit of [led_test_r2](../revisions/led_test_r2.kicad_sch), described again in today's format in [circuit.json](circuit.json).
- **How:** [simulation.json](simulation.json) holds the models, the corners and the limits. The results are in [run/results.json](run/results.json).
- **Corners, all assumed:** 5 V and 1 kΩ; +5 % supply, −1 % resistor, 70 °C; −5 % supply, +1 % resistor, −20 °C.
- **Result:** 2.60 to 3.34 mA through the LED, at most 11 mW in R1. All four values stay within their limits.
- **What it does not prove:** no LED was chosen. The LED's model is our own, fitted to the 2.0 V at 3 mA that the
  [README](../README.md) assumes. That its voltage falls by 2 mV per degree is assumed too, as is usual for LEDs.

Run it again, into a new folder:

    python -m tools.simulation run projects/led_test/simulation_r1/circuit.json projects/led_test/simulation_r1/simulation.json --output build/led-sim
