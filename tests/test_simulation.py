import contextlib
import io
import json
import math
import os
from pathlib import Path
import tempfile
import unittest

from tools import calculations
from tools.simulation import measure, netlist
from tools.simulation.runner import run, validate_spec
from tools.synthesis import electrical

LED = {
    "schema_version": 2, "name": "led_fixture",
    "nets": [{"name": "VIN_5V", "kind": "power"}, {"name": "LED_A", "kind": "signal"},
             {"name": "GND", "kind": "power"}],
    "components": [
        {"reference": "J1", "symbol": "Connector_Generic:Conn_01x02", "value": "PWR_IN_5V",
         "pins": {"1": "VIN_5V", "2": "GND"},
         "footprint": {"library_id": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
                       "pad_to_pin": {"1": "1", "2": "2"}}},
        {"reference": "R1", "symbol": "Device:R", "value": "1k", "pins": {"1": "VIN_5V", "2": "LED_A"},
         "footprint": {"library_id": "Resistor_SMD:R_0805_2012Metric", "pad_to_pin": {"1": "1", "2": "2"}}},
        {"reference": "D1", "symbol": "Device:LED", "value": "LED", "pins": {"1": "GND", "2": "LED_A"},
         "footprint": {"library_id": "LED_SMD:LED_0805_2012Metric", "pad_to_pin": {"1": "1", "2": "2"}}},
    ],
    "power_sources": [
        {"net": "VIN_5V", "reference": "J1", "pin": "1", "reason": "External regulated 5 V supply"},
        {"net": "GND", "reference": "J1", "pin": "2", "reason": "External supply return"}],
}

LED_SIMULATION = {
    "ground_net": "GND",
    "parameters": {"VS": 5.0, "R": 1000},
    "models": [{"name": "LEDGEN", "text": ".model LEDGEN D(IS=4.8e-20 N=2 RS=10)",
                "basis": "authored: fitted to Vf = 2.0 V at 3 mA"}],
    "elements": {"D1": {"template": "D{ref} {pin:2} {pin:1} LEDGEN"},
                 "R1": {"template": "R{ref} {pin:1} {pin:2} {p:R}"}},
    "not_simulated": {"J1": "Connector; the external supply is fixture VSUP"},
    "fixtures": [{"id": "VSUP", "line": "VSUP {net:VIN_5V} {net:GND} DC {p:VS}", "purpose": "Supply"}],
    "corners": [{"name": "nominal"},
                {"name": "max_current", "parameters": {"VS": 5.25, "R": 990}, "temperature_c": 70},
                {"name": "min_current", "parameters": {"VS": 4.75, "R": 1010}, "temperature_c": -20}],
    "analyses": [{"id": "dc", "type": "op"}],
    "measures": [
        {"id": "I_LED", "analysis": "dc", "kind": "value", "signal": {"current": "VSUP"},
         "min": 0.0025, "max": 0.0035, "unit": "A", "requirement": "approximately 3 mA"},
        {"id": "P_R1", "analysis": "dc", "kind": "value", "signal": {"device": "R1", "parameter": "p"},
         "max": 0.0625, "unit": "W", "requirement": "R1 at most 50% of 125 mW"}],
}

RC = {
    "schema_version": 2, "name": "rc_fixture",
    "nets": [{"name": "IN", "kind": "signal"}, {"name": "OUT", "kind": "signal"}, {"name": "GND", "kind": "power"}],
    "components": [
        {"reference": "R1", "symbol": "Device:R", "value": "10k", "pins": {"1": "IN", "2": "OUT"},
         "footprint": None},
        {"reference": "C1", "symbol": "Device:C", "value": "100n", "pins": {"1": "OUT", "2": "GND"},
         "footprint": None}],
    "power_sources": [],
}

RC_SIMULATION = {
    "ground_net": "GND", "parameters": {}, "models": [], "elements": {}, "not_simulated": {},
    "fixtures": [{"id": "VIN", "line": "VIN {net:IN} {net:GND} DC 0 AC 1 PULSE(0 1 0 1u 1u 1 2)",
                  "purpose": "Unit step and AC stimulus"}],
    "corners": [{"name": "nominal"}],
    "analyses": [{"id": "freq", "type": "ac", "points_per_decade": 100, "start_hz": 1, "stop_hz": 100000},
                 {"id": "step", "type": "tran", "step_s": 1e-5, "stop_s": 0.01},
                 {"id": "hiss", "type": "noise", "output": {"voltage": "OUT"}, "input_source": "VIN",
                  "points_per_decade": 50, "start_hz": 0.01, "stop_hz": 1e7}],
    "measures": [
        {"id": "f_c", "analysis": "freq", "kind": "frequency_at_gain_db", "level_db": -3.0103,
         "signal": {"voltage": "OUT"}, "relative_to": {"voltage": "IN"}, "min": 155, "max": 163,
         "unit": "Hz", "requirement": "fc = 1/(2 pi R C) = 159.15 Hz"},
        {"id": "g_1k", "analysis": "freq", "kind": "gain_db_at", "at": 1000, "signal": {"voltage": "OUT"},
         "max": -15, "unit": "dB", "requirement": "first-order rolloff"},
        {"id": "v_tau", "analysis": "step", "kind": "value_at", "at": 0.001, "signal": {"voltage": "OUT"},
         "min": 0.62, "max": 0.645, "unit": "V", "requirement": "1 - 1/e at t = RC"},
        {"id": "noise", "analysis": "hiss", "kind": "output_noise_vrms", "min": 1.9e-7, "max": 2.15e-7,
         "unit": "V", "requirement": "kT/C noise = 203.6 nV RMS"}],
}


class ValueAndSafetyTests(unittest.TestCase):
    def test_component_values(self):
        cases = {"1k": 1e3, "4k7": 4.7e3, "4.7u": 4.7e-6, "100nF": 1e-7, "2R2": 2.2, "1M": 1e6,
                 "1 kΩ": 1e3, "1k 1%": 1e3, "10uF 25V": 1e-5, "0.1u": 1e-7, "330": 330.0, "1m": 1e-3}
        for text, expected in cases.items():
            self.assertTrue(math.isclose(netlist.parse_value(text), expected), text)
        for text in ("LED", "PWR_IN_5V", "4.7k7", ""):
            self.assertIsNone(netlist.parse_value(text), text)

    def test_unsafe_spice_rejected(self):
        for text in (".control\nshell calc\n.endc", ".include C:/secret.lib", ".lib x.lib tt",
                     ".options temp=500", "shell rm"):
            with self.assertRaises(ValueError, msg=text):
                netlist.safe_lines(text, "test", allow_directives=True)
        self.assertEqual(netlist.safe_lines(".subckt A 1 2\nR1 1 2 1k\n.ends\n* c", "ok", allow_directives=True),
                         [".subckt A 1 2", "R1 1 2 1k", ".ends"])

    def test_netlist_follows_circuit_connectivity(self):
        text, coverage = netlist.build(LED, LED_SIMULATION, LED_SIMULATION["corners"][1])
        self.assertIn("RR1 n_vin_5v n_led_a 990.0", text)
        self.assertIn("DD1 n_led_a 0 LEDGEN", text)
        self.assertIn(".options temp=70.0", text)
        self.assertEqual(coverage["excluded"], {"J1": "Connector; the external supply is fixture VSUP"})

    def test_every_component_must_be_covered(self):
        spec = json.loads(json.dumps(LED_SIMULATION))
        del spec["not_simulated"]["J1"]
        with self.assertRaisesRegex(ValueError, "J1"):
            netlist.build(LED, spec, spec["corners"][0])

    def test_unmodelled_connected_pin_rejected(self):
        spec = json.loads(json.dumps(LED_SIMULATION))
        spec["elements"]["D1"]["template"] = "D{ref} {pin:2} 0 LEDGEN"
        with self.assertRaisesRegex(ValueError, "neither modelled nor justified"):
            netlist.build(LED, spec, spec["corners"][0])

    def test_spec_validation(self):
        spec = json.loads(json.dumps(LED_SIMULATION))
        spec["measures"][0].pop("min")
        spec["measures"][0].pop("max")
        with self.assertRaisesRegex(ValueError, "acceptance bound"):
            validate_spec(spec)


class MeasurementTests(unittest.TestCase):
    def test_ac_crossing_interpolates_on_log_frequency(self):
        xs = [10 ** (k / 100) for k in range(0, 501)]
        ys = [1 / complex(1, f / 159.155) for f in xs]
        data = {"type": "ac", "x": xs, "vectors": {"v(n_out)": ys}}
        value = measure.evaluate({"kind": "frequency_at_gain_db", "level_db": -3.0103,
                                  "signal": {"voltage": "OUT"}}, data, {"OUT": "n_out"}, {})
        self.assertAlmostEqual(value, 159.155, delta=0.2)


class CalculationTests(unittest.TestCase):
    def calc(self, **changes):
        base = {"id": "I_max", "description": "max current", "principle": "KVL and Ohm's law",
                "inputs": {"Vs": 5.25, "Vf": 1.8, "R": 990}, "expression": "(Vs - Vf) / R",
                "result": 0.0034848, "unit": "A"}
        return {**base, **changes}

    def test_correct_and_chained(self):
        chained = {"id": "P_R", "description": "R power", "principle": "P = I^2 R", "inputs": {"R": 990},
                   "expression": "I_max ** 2 * R", "result": 0.012022, "unit": "W"}
        records, blockers = calculations.check([self.calc(), chained])
        self.assertEqual(blockers, [])
        self.assertTrue(all(r["arithmetic_ok"] for r in records))

    def test_wrong_arithmetic_blocks(self):
        _, blockers = calculations.check([self.calc(result=0.00366)])
        self.assertIn("claimed 0.00366", blockers[0])

    def test_prose_and_unsafe_expressions_block(self):
        self.assertIn("prose-only", calculations.check(["R = 1k"])[1][0])
        for expression in ("__import__('os')", "Vs.real", "open('x')", "[1][0]"):
            _, blockers = calculations.check([self.calc(expression=expression)])
            self.assertIn("could not be evaluated", blockers[0], expression)

    def test_simulation_cross_check(self):
        summary = {"measures": {"I_LED": {"values": {"max_current": 0.00313}}}}
        target = {"measure": "I_LED", "corner": "max_current", "tolerance_rel": 0.05}
        _, blockers = calculations.check([self.calc(check_against=target)], summary)
        self.assertIn("disagrees with simulation", blockers[0])
        target["tolerance_rel"] = 0.15
        records, blockers = calculations.check([self.calc(check_against=target)], summary)
        self.assertEqual(blockers, [])
        self.assertTrue(records[0]["simulation"]["agrees"])


class ElectricalRuleTests(unittest.TestCase):
    def entry(self, ref, symbol, pins, types):
        return {"virtual": False, "component": {"reference": ref, "symbol": symbol, "pins": pins},
                "symbol": {"pins": {n: {"name": n, "electrical_type": t} for n, t in types.items()}}}

    def test_floating_input_and_missing_decoupling(self):
        u1 = self.entry("U1", "Amplifier_Operational:X", {"1": {"no_connect": "unused"}, "2": "VCC", "3": "GND"},
                        {"1": "input", "2": "power_in", "3": "power_in"})
        model = {"entries": [u1], "endpoints": {}, "nets": {"VCC": {}, "GND": {}}}
        result = electrical.check({}, model)
        self.assertIn("left unconnected", result["blockers"][0])
        self.assertIn("VCC has no capacitor", result["warnings"][0])
        c1 = self.entry("C1", "Device:C", {"1": "VCC", "2": "GND"}, {"1": "passive", "2": "passive"})
        model["entries"].append(c1)
        self.assertEqual(electrical.check({}, model)["warnings"], [])


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "uses KiCad's bundled ngspice")
class NgspiceIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.out = Path(temporary.name) / "sim"

    def test_led_corners(self):
        summary = run(LED, LED_SIMULATION, self.out)
        self.assertTrue(summary["passed"], summary)
        values = summary["measures"]["I_LED"]["values"]
        self.assertLess(values["min_current"], values["nominal"])
        self.assertLess(values["nominal"], values["max_current"])
        self.assertTrue((self.out / "max_current.cir").is_file())
        self.assertIn("authored", summary["warnings"][0])

    def test_footprints_of_the_project_itself(self):
        from tools.kicad_cli import KiCad, host
        from tools.simulation.__main__ import main
        folder = self.out.parent
        installed = host.share(KiCad(log=folder / "kicad.jsonl").executable) / "footprints/Resistor_SMD.pretty/R_0805_2012Metric.kicad_mod"
        (folder / "own/Our_Parts.pretty").mkdir(parents=True)
        (folder / "own/Our_Parts.pretty/R_0805_2012Metric.kicad_mod").write_bytes(installed.read_bytes())
        circuit = json.loads(json.dumps(LED))
        circuit["components"][1]["footprint"]["library_id"] = "Our_Parts:R_0805_2012Metric"          # a library that KiCad does not have
        for name, data in (("circuit", circuit), ("simulation", LED_SIMULATION)):
            (folder / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
        command = ["run", str(folder / "circuit.json"), str(folder / "simulation.json"), "--output", str(self.out)]
        with self.assertRaisesRegex(Exception, "Our_Parts"):
            main(command)
        self.assertFalse(self.out.exists())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([*command, "--footprint-lib", str(folder / "own")]), 0)

    def test_rc_matches_first_principles(self):
        summary = run(RC, RC_SIMULATION, self.out)
        self.assertTrue(summary["passed"], summary["measures"])
        self.assertAlmostEqual(summary["measures"]["f_c"]["values"]["nominal"], 1 / (2 * math.pi * 1e-3),
                               delta=0.5)

    def test_failing_bound_and_broken_model_are_reported(self):
        spec = json.loads(json.dumps(LED_SIMULATION))
        spec["measures"][0]["max"] = 0.003
        summary = run(LED, spec, self.out)
        self.assertEqual(summary["failed_measures"], ["I_LED"])
        spec = json.loads(json.dumps(LED_SIMULATION))
        spec["elements"]["D1"]["template"] = "D{ref} {pin:2} {pin:1} MISSINGMODEL"
        summary = run(LED, spec, Path(str(self.out) + "2"))
        self.assertFalse(summary["passed"])
        self.assertEqual(len(summary["failed_corners"]), 3)
