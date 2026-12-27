"""Planning validation/gates; test-only approvals never authorize native generation."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest

from tools.kicad_cli import host
from tools.kicad_cli.runner import discover
from tools.planning.demo import demo,claim
from tools.planning.schema import validate
from tools.planning.workflow import assess,calculate,review,approve,require_approval,generate
from tools.schematic.library import Library


class PlanningSchemaTests(unittest.TestCase):
    def test_explicit_codex_interpretation_and_invalid_schema(self):
        validate(demo())
        for change in (lambda p:p.pop("requirements"),lambda p:p.update({"schema_version":True}),
                       lambda p:p["interpretation"].update({"method":"deterministic_natural_language_parser"}),
                       lambda p:p.update({"silently_drop_interfaces":True})):
            plan=demo();change(plan)
            with self.subTest(change=change),self.assertRaises(ValueError):validate(plan)

    def test_conditional_led_calculations_and_bounds(self):
        c=calculate(demo())
        self.assertAlmostEqual(c["nominal_current_a"],.003)
        self.assertAlmostEqual(c["maximum_operating_current_a"],3.45/950)
        self.assertAlmostEqual(c["shorted_led_fault_current_a"],5.25/950)
        self.assertAlmostEqual(c["shorted_led_resistor_power_w"],5.25**2/950)
        self.assertGreater(c["fault_power_margin_w"],0)
        self.assertAlmostEqual(c["minimum_led_voltage_headroom_v"],2.55)
        for value in (-1,float("nan")):
            plan=demo();plan["led_calculation"]["resistance_ohm"]["value"]=value
            with self.assertRaises(ValueError):calculate(plan)
        plan=demo();plan["requirements"]["current"]["target_a"]["unit"]="mA"
        with self.assertRaisesRegex(ValueError,"unit"):calculate(plan)


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION")=="1","Set KICAD_INTEGRATION=1: installed KiCad libraries")
class EngineeringPlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path("build").mkdir(exist_ok=True)
        cls.root=Path(tempfile.mkdtemp(prefix="planning-tests-",dir="build")).resolve()
        cls.library=Library(host.share(discover())/"symbols")

    def plan(self,name,edit=lambda p:None):
        data=demo();edit(data)
        path=self.root/(name+".json");path.write_text(json.dumps(data),encoding="utf-8")
        return path

    def test_demo_eligible_but_not_verified_product(self):
        result=assess(self.plan("valid"),self.library)
        self.assertTrue(result["eligible_for_approval"])
        self.assertTrue(result["assumptions_acknowledgment_required"])
        self.assertFalse(result["manufacturing_release_allowed"])
        self.assertEqual(len(result["footprints"]),3)
        self.assertTrue(result["warnings"])

    def test_missing_datasheets_block_verified_product(self):
        result=assess(self.plan("missing-datasheets",lambda p:p.update({"purpose":"verified_product"})),self.library)
        self.assertFalse(result["eligible_for_approval"])
        self.assertTrue(any("datasheet" in b for b in result["blockers"]))

    def test_unsuitable_voltage_and_resistor_power_ratings(self):
        for key,value in (("maximum_voltage_v",3.3),("rated_power_w",.01)):
            def edit(p):p["components"][1]["ratings"][key]=claim(value,"V" if key=="maximum_voltage_v" else "W")
            result=assess(self.plan("bad-rating-"+key,edit),self.library)
            self.assertFalse(result["eligible_for_approval"])
            self.assertTrue(any("Unsuitable" in b for b in result["blockers"]))

    def test_contradictory_pin_assignments_and_function_names(self):
        for index,edit in enumerate((lambda p:p["circuit"]["components"][2].update({"pins":{"1":"LED_A","2":"GND"}}),
                                      lambda p:p["components"][2].update({"pin_functions":{"1":"A","2":"K"}}))):
            result=assess(self.plan("bad-pin-"+str(index),edit),self.library)
            self.assertFalse(result["eligible_for_approval"])
            self.assertTrue(any("Contradictory" in b for b in result["blockers"]))

    def test_unknown_or_unsupported_kicad_symbol(self):
        for index,symbol in enumerate(("Device:NOT_A_REAL_SYMBOL","Amplifier_Operational:LM358")):
            result=assess(self.plan("bad-symbol-"+str(index),lambda p:p["circuit"]["components"][1].update({"symbol":symbol})),self.library)
            self.assertFalse(result["eligible_for_approval"])
            self.assertTrue(any("symbol" in b.lower() for b in result["blockers"]))

    def test_unsupported_interfaces_and_safety_are_not_simplified(self):
        def edit(p):
            p["requirements"]["interfaces"].append({"name":"sensor_bus","kind":"I2C","pins":{"SDA":"DATA","SCL":"CLK"},"claim":claim("Required I2C bus")})
            p["requirements"]["safety"]["medical_or_life_safety"]=True
        path=self.plan("unsupported",edit)
        result=assess(path,self.library)
        self.assertFalse(result["eligible_for_approval"])
        self.assertTrue(any("Interface extension" in b for b in result["blockers"]))
        self.assertTrue(any("Safety extension" in b for b in result["blockers"]))
        directory=self.root/"unsupported-review";review(path,directory)
        with self.assertRaisesRegex(ValueError,"cannot be approved"):
            approve(path,directory,self.root/"forbidden.json","TEST ONLY",True,test_only=True)

    def test_verified_claim_cannot_use_assumption_as_evidence(self):
        path=self.plan("false-evidence",lambda p:p["components"][2]["ratings"].update({"maximum_current_a":claim(.02,"A","verified")}))
        with self.assertRaisesRegex(ValueError,"assumptions cannot"):
            assess(path,self.library)

    def test_missing_approval_creates_no_native_files(self):
        path=self.plan("unapproved");out=self.root/"unapproved-output"
        with self.assertRaises(FileNotFoundError):generate(path,self.root/"does-not-exist.json",out)
        self.assertFalse(out.exists())

    def test_assumption_gate_test_receipt_and_stale_plan(self):
        path=self.plan("gate");directory=self.root/"gate-review";review(path,directory)
        with self.assertRaisesRegex(ValueError,"acknowledgment"):
            approve(path,directory,self.root/"no-ack.json","TEST ONLY",False,test_only=True)
        receipt=self.root/"test-only-approval.json"
        approve(path,directory,receipt,"TEST ONLY: synthetic unit receipt, not user approval",True,test_only=True)
        with self.assertRaisesRegex(ValueError,"test receipts cannot"):
            require_approval(path,receipt)
        out=self.root/"test-receipt-output"
        with self.assertRaises(ValueError):generate(path,receipt,out)
        self.assertFalse(out.exists())
        data=json.loads(path.read_text());data["architecture"]["description"]+=" Changed after review."
        path.write_text(json.dumps(data),encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"changed"):
            approve(path,directory,self.root/"stale-approval.json","TEST ONLY",True,test_only=True)

    def test_missing_local_datasheet_snapshot_blocks(self):
        def edit(p):
            p["purpose"]="verified_product"
            p["evidence"].append({"id":"MISSING_TEST_ONLY","kind":"manufacturer_datasheet","uri":"https://example.invalid/not-a-datasheet",
                "locator":"TEST ONLY invalid evidence","summary":"Not an actual datasheet","reviewed_by":"Unit test fixture", "local_file":"missing.pdf","sha256":"0"*64,"mpn":"TEST_ONLY_NOT_A_PRODUCT"})
            p["components"][2]["datasheet_id"]="MISSING_TEST_ONLY"
        result=assess(self.plan("missing-snapshot",edit),self.library)
        self.assertFalse(result["eligible_for_approval"])
        self.assertTrue(any("snapshot missing" in b for b in result["blockers"]))

    def test_declared_package_dimensions_must_match_installed_geometry(self):
        def edit(p):p["components"][1]["package_dimensions_mm"]=claim({"pin_pitch_mm":1.0,"body_x_mm":6.3,"body_y_mm":2.5},"mm")
        result=assess(self.plan("bad-package",edit),self.library)
        self.assertFalse(result["eligible_for_approval"])
        self.assertTrue(any("pin pitch" in b for b in result["blockers"]))

    def test_fractional_resistance_cannot_silently_round_circuit_value(self):
        def edit(p):
            p["led_calculation"]["resistance_ohm"]["value"]=1000.5
            p["requirements"]["current"]["target_a"]["value"]=3/1000.5
            p["circuit"]["components"][1]["value"]="1000"
        result=assess(self.plan("fractional-contradiction",edit),self.library)
        self.assertFalse(result["eligible_for_approval"])
        self.assertTrue(any("resistor value contradicts" in b for b in result["blockers"]))


if __name__=="__main__":
    unittest.main()
