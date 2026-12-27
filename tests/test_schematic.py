"""Phase 2A tests use installed libraries and real KiCad, without subprocess mocks."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import UUID
import xml.etree.ElementTree as ET

from tools.kicad_cli import KiCad, host
from tools.kicad_cli.runner import audit, command, fingerprint
from tools.schematic.generator import assert_connectivity, generate, load_spec, validate_spec
from tools.schematic.library import Library
from tools.schematic.sexpr import child, children, dumps, parse


class SExpressionTests(unittest.TestCase):
    def test_roundtrip_quotes_unicode_and_backslashes(self):
        source = '(root (value "LED Ω \\"test\\" C:\\\\parts") (n 1 2))'
        self.assertEqual(parse(dumps(parse(source))), parse(source))

    def test_malformed_sexpressions_rejected(self):
        for text in ('(root', '(root "unterminated)', ')', '(a)(b)', 'x', '(x)garbage'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "Set KICAD_INTEGRATION=1: installed KiCad libraries")
class SpecificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log = Path("logs/phase2a-tests.jsonl")
        cls.tool = KiCad(log=cls.log)
        cls.library = Library(host.share(cls.tool.executable) / "symbols")
        cls.spec = load_spec("projects/led_test/circuit.json")
        Path("build").mkdir(exist_ok=True)
        cls.root = Path(tempfile.mkdtemp(prefix="phase2a-spec-", dir="build"))

    def reject(self, spec, pattern):
        with self.assertRaisesRegex(ValueError, pattern) as caught:
            validate_spec(spec, self.library)
        audit(self.log, {"type": "test_validation", "test": self.id(), "passed": True,
                         "expected_rejection": str(caught.exception)})

    def test_installed_symbols_and_pin_electrical_types(self):
        resolved = validate_spec(self.spec, self.library)
        led = resolved[2]["symbol"]["pins"]
        self.assertEqual((led["1"]["name"], led["2"]["name"]), ("K", "A"))
        self.assertTrue(all(p["electrical_type"] == "passive" for entry in resolved for p in entry["symbol"]["pins"].values()))
        flag = self.library.resolve("power:PWR_FLAG")
        self.assertEqual(flag["pins"]["1"]["electrical_type"], "power_out")

    def test_led_requirement_calculations(self):
        self.assertEqual(self.spec["supply_voltage_v"], 5.0)
        resistor = next(c for c in self.spec["components"] if c["reference"] == "R1")
        self.assertEqual(resistor["value"], "1k")
        supply, resistance, assumed_vf = self.spec["supply_voltage_v"], 1000, 2.0
        self.assertAlmostEqual((supply - assumed_vf) / resistance, .003)
        self.assertAlmostEqual(supply / resistance, .005)
        self.assertAlmostEqual(supply ** 2 / resistance, .025)
        audit(self.log, {"type": "test_validation", "test": self.id(), "passed": True,
                         "supply_v": supply, "resistor_ohm": resistance, "assumed_led_vf_v": assumed_vf,
                         "nominal_current_a": .003, "zero_drop_current_a": .005,
                         "worst_resistor_power_w_at_nominal_supply_and_resistance": .025})

    def test_invalid_symbol_ids(self):
        for symbol in ("Device:Does_Not_Exist", "AbsentLibrary:R", "DeviceR", "../Device:R", "Device:../R", 42):
            spec = deepcopy(self.spec)
            spec["components"][1]["symbol"] = symbol
            with self.subTest(symbol=symbol):
                self.reject(spec, "symbol|library|inheritance")

    def test_invalid_pin_number(self):
        spec = deepcopy(self.spec)
        spec["components"][1]["pins"]["99"] = "VCC_5V"
        self.reject(spec, "Invalid pin numbers")

    def test_missing_pin_connection(self):
        spec = deepcopy(self.spec)
        del spec["components"][2]["pins"]["2"]
        self.reject(spec, "missing connections")

    def test_undeclared_and_unused_nets(self):
        spec = deepcopy(self.spec)
        spec["components"][2]["pins"]["2"] = "UNKNOWN"
        self.reject(spec, "Undeclared net")
        spec = deepcopy(self.spec)
        spec["nets"].append("UNUSED")
        self.reject(spec, "at least two pins")

    def test_single_endpoint_net_rejected(self):
        spec = deepcopy(self.spec)
        spec["nets"].append("ISOLATED")
        spec["components"][1]["pins"]["2"] = "ISOLATED"
        self.reject(spec, "at least two pins")

    def test_duplicate_references_and_nets(self):
        spec = deepcopy(self.spec)
        spec["components"][1]["reference"] = "J1"
        self.reject(spec, "duplicate reference")
        spec = deepcopy(self.spec)
        spec["nets"].append("GND")
        self.reject(spec, "Duplicate net")

    def test_malformed_structures(self):
        bad = [None, [], {}, {**self.spec, "components": "bad"}, {**self.spec, "schema_version": True},
               {**self.spec, "nets": [None]}, {**self.spec, "unknown": 1},
               {**self.spec, "supply_voltage_v": -5}, {**self.spec, "supply_voltage_v": float("nan")},
               {**self.spec, "notes": "bad"}]
        for spec in bad:
            with self.subTest(spec=repr(spec)[:100]):
                self.reject(spec, ".+")

    def test_malformed_component_fields(self):
        for key, value in (("pins", []), ("value", None), ("reference", "R?"),
                           ("at", [float("nan"), 50]), ("at", [50, 50, 90]), ("at", [51, 51])):
            spec = deepcopy(self.spec)
            spec["components"][1][key] = value
            with self.subTest(key=key, value=value):
                self.reject(spec, ".+")

    def test_malformed_json_duplicate_keys_and_nonfinite_values(self):
        for index, text in enumerate(('{"broken":', '{"a":1,"a":2}', '{"value":NaN}', '{"value":Infinity}')):
            path = self.root / f"malformed-{index}.json"
            path.write_text(text)
            with self.subTest(text=text), self.assertRaises(ValueError):
                load_spec(path)

    def test_inherited_installed_symbol_resolution(self):
        # The actual installed diode library contains inherited device definitions.
        path = self.library.root / "Diode.kicad_sym"
        tree = parse(path.read_text(encoding="utf-8"))
        alias = next(symbol for symbol in children(tree, "symbol") if children(symbol, "extends"))
        result = self.library.resolve("Diode:" + alias[1])
        self.assertFalse(children(result["definition"], "extends"))
        self.assertEqual(set(result["pins"]), {"1", "2"})

    def test_multiunit_symbol_rejected_explicitly(self):
        with self.assertRaisesRegex(ValueError, "single-unit"):
            self.library.resolve("Amplifier_Operational:LM358")

    def test_invalid_generation_does_not_create_output(self):
        spec = deepcopy(self.spec)
        spec["components"][1]["pins"]["99"] = "GND"
        source, output = self.root / "invalid.json", self.root / "must-not-exist.kicad_sch"
        source.write_text(json.dumps(spec))
        with self.assertRaises(ValueError):
            generate(source, output, log=self.log)
        self.assertFalse(output.exists())


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "Set KICAD_INTEGRATION=1: real KiCad")
class GeneratedSchematicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.log = Path("logs/phase2a-tests.jsonl")
        cls.tool = KiCad(log=cls.log)
        cls.spec_path = Path("projects/led_test/circuit.json")
        cls.spec = load_spec(cls.spec_path)
        Path("build").mkdir(exist_ok=True)
        cls.root = Path(tempfile.mkdtemp(prefix="phase2a-real-", dir="build"))
        cls.sch = cls.root / "generated.kicad_sch"
        cls.manifest = generate(cls.spec_path, cls.sch, log=cls.log)
        cls.baseline = fingerprint(cls.sch)
        cls.tool.netlist(cls.sch, cls.root / "netlist.xml")
        cls.library = Library(host.share(cls.tool.executable) / "symbols")

    def test_real_erc_zero_findings(self):
        result = self.tool.erc(self.sch, self.root / "erc.json")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["findings"], {"error": 0, "warning": 0, "exclusion": 0})

    def test_real_netlist_matches_spec(self):
        result = assert_connectivity(self.spec, self.root / "netlist.xml", log=self.log, library=self.library)
        self.assertEqual((result["components"], result["pins"]), (3, 6))
        self.assertEqual(result["nets"]["/LED_A"], [("D1", "2"), ("R1", "2")])

    def test_uuid_library_embedding_and_instance_paths(self):
        tree = parse(self.sch.read_text(encoding="utf-8"))
        root_id = child(tree, "uuid")[1]
        UUID(root_id)
        definitions = children(child(tree, "lib_symbols"), "symbol")
        self.assertEqual(len(definitions), 3)
        instances = children(tree, "symbol")
        self.assertEqual(len(instances), 3)
        ids = []
        def visit(node):
            if node and node[0] == "uuid":
                UUID(node[1])
                ids.append(node[1])
            for item in node:
                if isinstance(item, list):
                    visit(item)
        visit(tree)
        self.assertEqual(len(ids), len(set(ids)))
        for instance in instances:
            project = child(child(instance, "instances"), "project")
            self.assertEqual(project[1], self.sch.stem)
            self.assertEqual(child(project, "path")[1], "/" + root_id)
        self.assertEqual(self.manifest["gui_compatibility"], "pending_manual_open_confirmation")

    def test_current_format_and_resistor_field_clearance(self):
        tree = parse(self.sch.read_text(encoding="utf-8"))
        self.assertEqual(str(child(tree, "version")[1]), "20260306")
        resistor = next(s for s in children(tree, "symbol")
                        if any(p[1:3] == ["Reference", "R1"] for p in children(s, "property")))
        x, y = map(float, child(resistor, "at")[1:3])
        fields = [p for p in children(resistor, "property") if p[1] in {"Reference", "Value"}]
        labels = [label for label in children(tree, "label")
                  if abs(float(child(label, "at")[1]) - x) < 1]
        for field in fields:
            fx, fy = map(float, child(field, "at")[1:3])
            self.assertGreaterEqual(fx - x, 5.0)
            for label in labels:
                lx, ly = map(float, child(label, "at")[1:3])
                # Conservative text rectangles: labels extend above their anchor,
                # fields are vertically centered. A positive vertical gap prevents
                # the observed R1 value / LED_A text collision.
                field_top, field_bottom = fy - .8, fy + .8
                label_top, label_bottom = ly - 1.3, ly + .2
                self.assertTrue(field_bottom + 1 < label_top or label_bottom + 1 < field_top)
            self.assertEqual(str(child(field, "do_not_autoplace")[1]), "yes")
            self.assertFalse(children(child(field, "effects"), "hide"))
        for field in children(resistor, "property"):
            if field[1] in {"Footprint", "Datasheet"}:
                self.assertEqual(str(child(field, "hide")[1]), "yes")

    def test_existing_schematic_never_overwritten(self):
        with self.assertRaisesRegex(ValueError, "new .kicad_sch"):
            generate(self.spec_path, self.sch, log=self.log)
        self.assertEqual(self.baseline, fingerprint(self.sch))

    def test_tampered_netlist_missing_swapped_extra_and_duplicate_pins(self):
        for mode in ("missing", "swapped", "extra", "duplicate", "value", "symbol", "electrical_type"):
            root = ET.parse(self.root / "netlist.xml").getroot()
            nets = root.findall("nets/net")
            if mode == "missing":
                nets[0].remove(nets[0].find("node"))
            elif mode == "swapped":
                node = nets[0].find("node")
                nets[0].remove(node)
                nets[1].append(node)
            elif mode in ("extra", "duplicate"):
                ET.SubElement(nets[0], "node", {"ref": "X99", "pin": "1"} if mode == "extra" else
                              dict(nets[0].find("node").attrib))
            elif mode == "value":
                root.find("components/comp/value").text = "wrong"
            elif mode == "symbol":
                root.find("components/comp/libsource").set("part", "wrong")
            else:
                nets[0].find("node").set("pintype", "power_out")
            path = self.root / f"tampered-{mode}.xml"
            ET.ElementTree(root).write(path, encoding="utf-8")
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                assert_connectivity(self.spec, path, log=self.log, library=self.library)

    def test_inherited_symbol_generated_erc_and_netlist(self):
        tree = parse((self.library.root / "Diode.kicad_sym").read_text(encoding="utf-8"))
        alias = next(symbol for symbol in children(tree, "symbol") if children(symbol, "extends"))
        spec = deepcopy(self.spec)
        spec["components"][2]["symbol"] = "Diode:" + alias[1]
        path = self.root / "inherited.json"
        path.write_text(json.dumps(spec))
        schematic = self.root / "inherited.kicad_sch"
        generate(path, schematic, log=self.log)
        self.assertTrue(self.tool.erc(schematic, self.root / "inherited-erc.json")["passed"])
        self.tool.netlist(schematic, self.root / "inherited-netlist.xml")
        self.assertTrue(assert_connectivity(spec, self.root / "inherited-netlist.xml", log=self.log,
                                           library=self.library)["passed"])

    def test_public_cli_verify(self):
        import sys
        result = command([sys.executable, "-m", "tools.schematic", "--log", str(self.log), "verify",
                          str(self.spec_path), str(self.sch), "--output-dir", str(self.root / "cli-validation")], self.log)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads((self.root / "cli-validation/verification.json").read_text())
        self.assertTrue(report["passed"])
        self.assertEqual(report["gui_compatibility"], "pending_manual_open_confirmation")
        self.assertIsNone(report["gui_confirmation"])

    @classmethod
    def tearDownClass(cls):
        if fingerprint(cls.sch) != cls.baseline:
            raise AssertionError("Generated schematic changed during validation")


if __name__ == "__main__":
    unittest.main()
