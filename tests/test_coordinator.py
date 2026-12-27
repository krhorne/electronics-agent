import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import coordinator as c
from tools.synthesis.demo import specification


@unittest.skipUnless(os.name == "nt", "Windows executable discovery")
class ExecutableDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        for patcher in (patch.object(c.Path, "home", return_value=self.home),
                        patch.object(c.shutil, "which", return_value=None),
                        patch.object(c.platform, "machine", return_value="AMD64"),
                        patch.dict(os.environ, {}, clear=True)):
            patcher.start();self.addCleanup(patcher.stop)

    def binary(self, version, editor=".vscode", arch="x64"):
        target = self.home / editor / "extensions" / f"openai.chatgpt-{version}-win32-{arch}" / "bin"
        target /= "windows-aarch64" if arch == "arm64" else "windows-x86_64"
        target.mkdir(parents=True)
        target /= "codex.exe"
        target.write_bytes(b"discovery-test-only; never executed")
        return target.resolve()

    def test_codex_extension_discovery_without_path(self):
        binary = self.binary("26.1021.22027")
        self.assertEqual(c.executable("codex"), str(binary))

    def test_newest_numeric_extension_version_and_insiders(self):
        self.binary("26.9.99999")
        newest = self.binary("26.10.1", editor=".vscode-insiders")
        incomplete = self.home / ".vscode/extensions/openai.chatgpt-99.0.0-win32-x64"
        incomplete.mkdir()
        self.assertEqual(c.executable("codex"), str(newest))

    def test_explicit_override_and_path_have_priority(self):
        old = self.binary("25.1.1")
        newest = self.binary("26.1.1")
        with patch.object(c.shutil,"which",return_value=str(old)):
            self.assertEqual(c.executable("codex"),str(old))
            with patch.dict(os.environ,{"ELECTRONICS_CODEX_EXE":str(newest)}):
                self.assertEqual(c.executable("codex"),str(newest))
        with patch.dict(os.environ,{"ELECTRONICS_CODEX_EXE":str(self.home/'missing.exe')}):
            with self.assertRaises(FileNotFoundError):c.executable("codex")

    def test_arm64_and_missing_installation(self):
        with self.assertRaisesRegex(ValueError,"codex executable missing"):c.executable("codex")
        binary = self.binary("26.10.1",arch="arm64")
        with patch.object(c.platform,"machine",return_value="ARM64"):
            self.assertEqual(c.executable("codex"),str(binary))


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=c.ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        patcher = patch.object(c, "RUNS", self.root / "build" / "coordinator")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.requirements = self.root / "request.md"
        self.requirements.write_text("555 fixture, schematic experiment", encoding="utf-8")
        self.circuit = specification()
        self.draft = {
            "requirements": ["555 schematic experiment"], "decisions": ["Use test fixture"],
            "calculations": ["Test data only"], "assumptions": ["5 V nominal"],
            "blockers": [], "circuit": self.circuit,
            "evidence": {
                "sources": [],
                "parts": [{"reference": part["reference"], "status": "unknown", "mpn": None}
                          for part in self.circuit["components"] if not part["reference"].startswith("#")],
            },
        }
        self.baseline = {"checks": ["Check supply and pin assignments"], "open_questions": []}
        self.pass_review = {"verdict": "pass", "independent_checks": ["Test review"],
                            "warnings": [], "blockers": []}
        self.args = argparse.Namespace(requirements=self.requirements, evidence=[], context=[],
                                       run="test-run", timeout=20, rounds=2, lead="claude",
                                       reviewer="codex", focused_review=False)

    def model_plan(self, responses):
        with (patch.object(c, "call_model", side_effect=responses) as call,
              patch.object(c, "executable"), redirect_stdout(io.StringIO())):
            c.plan(self.args)
        return call

    def test_independent_baseline_and_revision(self):
        revise = {**self.pass_review, "verdict": "revise", "blockers": ["Clarify supply"]}
        with patch.object(c, "assess", return_value={"blockers": []}):
            call = self.model_plan([self.baseline, self.draft, revise, self.draft, self.pass_review])
        self.assertEqual([args.args[0] for args in call.call_args_list],
                         ["codex", "claude", "codex", "claude", "codex"])
        first = call.call_args_list[0].args[2]
        self.assertNotIn("proposal", first)
        self.assertEqual(first["layout_rules"]["grid_mm"], 1.27)
        self.assertIn("Omit at", first["layout_rules"]["optional_placement"])
        self.assertIn("no flags are inserted automatically", first["power_rules"])
        self.assertNotIn("baseline", call.call_args_list[1].args[2])
        self.assertEqual(call.call_args_list[3].args[2]["previous_review"], revise)
        run = c.run_path("test-run")
        self.assertEqual(c.read_json(run / "ready.json")["round"], 2)
        self.assertFalse((run / "approval.json").exists())
        self.assertFalse(list(run.rglob("*.kicad_sch")))

    @unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real installed-library assessment")
    def test_off_grid_proposal_is_revised_before_approval(self):
        bad = json.loads(json.dumps(self.led_draft()))
        bad["circuit"]["components"][0]["at"] = [50, 50]
        revise = {**self.pass_review, "verdict": "revise", "blockers": ["Correct rejected grid placement"]}
        call = self.model_plan([self.baseline, bad, revise, self.led_draft(), self.pass_review])
        run = c.run_path("test-run")
        self.assertIn("Invalid A3 grid placement", c.read_json(run / "round-01/assessment.json")["blockers"][0])
        self.assertEqual(c.read_json(run / "round-02/assessment.json")["blockers"], [])
        self.assertEqual(c.read_json(run / "ready.json")["round"], 2)
        self.assertIn("layout_rules", call.call_args_list[3].args[2])
        self.assertFalse((run / "approval.json").exists())
        self.assertFalse(list(run.rglob("*.kicad_sch")))

    def test_python_blocker_overrides_model_pass(self):
        with patch.object(c, "assess", return_value={"blockers": ["Unsupported"]}):
            with self.assertRaisesRegex(ValueError, "Generation blocked"):
                self.model_plan([self.baseline, self.draft, self.pass_review, self.draft, self.pass_review])
        self.assertFalse((c.run_path("test-run") / "ready.json").exists())

    def test_missing_approval_and_stale_review_block_generation(self):
        with patch.object(c, "assess", return_value={"blockers": []}):
            self.model_plan([self.baseline, self.draft, self.pass_review])
            with self.assertRaises(FileNotFoundError):
                c.generate(self.args)
            run = c.run_path("test-run")
            (run / "requirements.md").write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "changed"):
                c.generate(self.args)
            self.assertFalse(list(run.rglob("*.kicad_sch")))

    def test_evidence_is_snapshotted_with_hash(self):
        source = self.root / "excerpt.md"
        source.write_text("fixture evidence", encoding="utf-8")
        run = c.run_path("test-run", create=True)
        c.inputs(run, self.requirements, [source])
        source.write_text("edited original", encoding="utf-8")
        entry, = c.read_index(run)
        self.assertEqual((run / entry["file"]).read_text(), "fixture evidence")
        self.assertEqual(entry["sha256"], c.sha(run / entry["file"]))

    def test_reference_keyed_claude_evidence(self):
        evidence = {"sources": [], "parts": {"D1": {"status": "unknown", "mpn": None}}}
        normalized = c.normalize_proposal({"circuit": self.circuit, "evidence": evidence})
        self.assertIs(normalized["circuit"], self.circuit)
        self.assertEqual(normalized["evidence"]["parts"],
                         [{"reference": "D1", "status": "unknown", "mpn": None}])

    def led_draft(self, **changes):
        from tests.test_simulation import LED, LED_SIMULATION
        calcs = [{"id": "I_max", "description": "Worst-case LED current", "principle": "KVL and Ohm's law",
                  "inputs": {"Vs": 5.25, "Vf": 1.8, "R": 990}, "expression": "(Vs - Vf) / R",
                  "result": 0.0034848, "unit": "A",
                  "check_against": {"measure": "I_LED", "corner": "max_current", "tolerance_rel": 0.15}}]
        draft = {**self.draft, "circuit": LED, "simulation": LED_SIMULATION, "calculations": calcs,
                 "evidence": {"sources": [], "parts": [
                     {"reference": ref, "status": "unknown", "mpn": None} for ref in ("J1", "R1", "D1")]}}
        return {**draft, **changes}

    def test_role_swap_and_reviewer_independence(self):
        self.args.lead, self.args.reviewer = "codex", "claude"
        with patch.object(c, "assess", return_value={"blockers": []}):
            call = self.model_plan([self.baseline, self.draft, self.pass_review])
        self.assertEqual([args.args[0] for args in call.call_args_list], ["claude", "codex", "claude"])
        self.assertIn("You are Claude, the independent", call.call_args_list[0].args[1])
        self.assertIn("You are Codex, lead", call.call_args_list[1].args[1])
        self.assertEqual(c.read_json(c.run_path("test-run") / "roles.json"), {"lead": "codex", "reviewer": "claude"})

    def test_claude_can_read_snapshotted_evidence(self):
        source = self.root / "datasheet.md"
        source.write_text("Table 1: VCC 4.5 to 16 V", encoding="utf-8")
        self.args.evidence = [source]
        with patch.object(c, "assess", return_value={"blockers": []}):
            call = self.model_plan([self.baseline, self.draft, self.pass_review])
        lead = call.call_args_list[1]
        self.assertEqual(sorted(lead.kwargs["readable"]), ["sources/01.md"])
        self.assertTrue(lead.args[2]["sources"][0]["readable"])
        self.assertIsNone(call.call_args_list[0].kwargs["readable"])  # Codex reviewer: text only.

    def test_unresolved_dispute_escalates_to_human(self):
        revise = {**self.pass_review, "verdict": "revise", "blockers": ["Use a 2 W resistor"]}
        disputed = {**self.draft, "disputes": ["Simulated R1 power is 12 mW; 2 W is unjustified"]}
        with patch.object(c, "assess", return_value={"blockers": []}):
            with self.assertRaisesRegex(ValueError, "human decision required"):
                self.model_plan([self.baseline, self.draft, revise, disputed, revise])
        disagreement = c.read_json(c.run_path("test-run") / "disagreement.json")
        self.assertEqual(disagreement["reviewer_blockers"], ["Use a 2 W resistor"])
        self.assertFalse((c.run_path("test-run") / "ready.json").exists())

    def test_focused_review_merges_conservatively(self):
        self.args.focused_review = True
        self.args.rounds = 1
        lens_reviews = [self.pass_review] * len(c.LENSES)
        lens_reviews[2] = {**self.pass_review, "verdict": "revise", "blockers": ["No reverse-polarity analysis"]}
        with patch.object(c, "assess", return_value={"blockers": []}):
            with self.assertRaisesRegex(ValueError, "Generation blocked"):
                self.model_plan([self.baseline, self.draft, *lens_reviews])
        review = c.read_json(c.run_path("test-run") / "round-01" / "review.json")
        self.assertEqual(review["verdict"], "revise")
        self.assertEqual(review["blockers"], ["[protection] No reverse-polarity analysis"])

    def test_response_parsing_tolerates_prose_but_not_garbage(self):
        self.assertEqual(c.parse_json('Here is the result:\n```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(c.parse_json('Result {"a": {"b": 2}} done'), {"a": {"b": 2}})
        with self.assertRaises(ValueError):
            c.parse_json("no json here")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            c.parse_json('{"a": 1, "a": 2}')

    @unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real KiCad and ngspice")
    def test_simulation_and_calculation_blockers_reach_review(self):
        wrong = self.led_draft()
        wrong["calculations"] = [{**wrong["calculations"][0], "result": 0.00366}]
        no_sim = self.led_draft(simulation=None)
        revise = {**self.pass_review, "verdict": "revise", "blockers": ["Fix the Python findings"]}
        with self.assertRaisesRegex(ValueError, "Generation blocked"):
            self.model_plan([self.baseline, wrong, revise, no_sim, revise])
        run = c.run_path("test-run")
        first = c.read_json(run / "round-01" / "assessment.json")
        self.assertTrue(first["simulation"]["passed"])
        self.assertTrue(any("claimed 0.00366" in b for b in first["blockers"]))
        second = c.read_json(run / "round-02" / "assessment.json")
        self.assertTrue(any("Simulation required" in b for b in second["blockers"]))
        self.assertIn("## Simulation (ngspice)", (run / "round-01" / "engineering-review.md").read_text())

    @unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real KiCad integration")
    def test_real_schematic_generation_and_drc_rejection(self):
        self.model_plan([self.baseline, self.led_draft(), self.pass_review])
        run = c.run_path("test-run")
        assessment = c.read_json(run / "round-01" / "assessment.json")
        self.assertEqual(assessment["blockers"], [])
        self.assertTrue(assessment["simulation"]["passed"])
        self.assertTrue(assessment["calculations"][0]["simulation"]["agrees"])
        self.assertTrue((run / "round-01" / "simulation.json").is_file())
        footprints = {item["reference"]: item for item in assessment["footprints"]}
        led = footprints["D1"]
        header = footprints["J1"]
        self.assertEqual([pad["number"] for pad in led["pad_geometry"]], ["1", "2"])
        self.assertTrue(led["front_markings"])
        self.assertEqual(header["pad_geometry"][0]["at_mm"], [0.0, 0.0])
        self.assertIn("(start -1.27 -0.635)", "\n".join(header["front_markings"]))
        approval = c.read_json(run / "ready.json")["digest"]
        token = f"APPROVE SCHEMATIC {approval}"
        with (patch.object(c.sys.stdin, "isatty", return_value=True),
              patch("builtins.input", return_value=token), redirect_stdout(io.StringIO())):
            c.approve(self.args)
        c.generate(self.args)
        generated, = run.glob("schematic-*")
        self.assertTrue(c.read_json(generated / "validation" / "verification.json")["connectivity"]["passed"])
        self.assertTrue(c.read_json(generated / "result.json")["passed"])
        board = next((c.ROOT / "projects" / "led_test" / "pcb_routed_r1").glob("*.kicad_pcb"))
        original = c.sha(board)
        board_args = argparse.Namespace(run="test-run", generation=generated.name, board=board)
        with self.assertRaisesRegex(ValueError, "parity failed"):
            c.verify_board(board_args)
        self.assertEqual(c.sha(board), original)
        checked, = run.glob("board-check-*")
        self.assertGreater(len(json.loads((checked / "drc.json").read_text())["schematic_parity"]), 0)
