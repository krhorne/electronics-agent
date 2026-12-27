"""Unit tests use explicit mocks; integration tests execute installed KiCad."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.kicad_cli import host
from tools.kicad_cli.runner import KiCad, OperationError, command, discover, fingerprint
from tests.native_copy import native_copy


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.log = Path("logs/unit") / (self.id() + ".jsonl")

    def test_actual_failed_command_recorded(self):
        result = command([sys.executable, "-c", "import sys; print('evidence'); sys.exit(7)"], self.log)
        event = json.loads(self.log.read_text().splitlines()[-1])
        self.assertEqual(result.returncode, 7)
        self.assertEqual(event["exit_code"], 7)
        self.assertIn("evidence", event["stdout"])

    def test_timeout_recorded_without_fabricated_exit_code(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            command([sys.executable, "-c", "import time; time.sleep(5)"], self.log, timeout=.05)
        event = json.loads(self.log.read_text().splitlines()[-1])
        self.assertIsNone(event["exit_code"])
        self.assertIn("error", event)

    def test_missing_executable_recorded(self):
        with self.assertRaises(FileNotFoundError):
            command([str(self.root / "missing.exe")], self.log)
        self.assertIsNone(json.loads(self.log.read_text().splitlines()[-1])["exit_code"])

    def test_bad_override_does_not_fall_back(self):
        with self.assertRaises(FileNotFoundError):
            discover(self.root / "missing.exe")

    def test_unsupported_version_rejected_mock(self):
        with patch("tools.kicad_cli.runner.discover", return_value=Path(sys.executable)), patch(
            "tools.kicad_cli.runner.command",
            return_value=subprocess.CompletedProcess([], 0, "9.0.0", "")):
            with self.assertRaises(OperationError):
                KiCad(log=self.log)

    def test_only_qualified_versions_mock(self):
        for version in ("10.0.8", "10.0.9"):
            host.require(SimpleNamespace(version=version), "This test")
        for version in ("10.0.7", "10.0.10", "10.1.0", "10.0.9-rc1", ""):
            with self.assertRaisesRegex(ValueError, "This test requires KiCad 10.0.8 or 10.0.9"):
                host.require(SimpleNamespace(version=version), "This test")

    def test_worker_needs_the_python_that_belongs_to_its_kicad_mock(self):
        for version, python, right in (("10.0.8", (3, 11, 5), True), ("10.0.9", (3, 9, 13), True), ("10.0.8", (3, 9, 13), False),
                                       ("10.0.9", (3, 11, 5), False), ("10.0.9", (3, 14, 3), False), ("10.1.0", (3, 9, 13), False)):
            pcbnew = SimpleNamespace(GetBuildVersion=lambda: version)
            with self.subTest(version=version, python=python), patch.object(host.sys, "version_info", python):
                if right:
                    host.require_native(pcbnew)
                else:
                    with self.assertRaisesRegex(ValueError, "Worker requires"):
                        host.require_native(pcbnew)

    def test_no_tool_has_a_version_check_of_its_own(self):
        own = re.compile(r"""(version|GetBuildVersion\(\))\s*(==|!=|in|not in)\s*[("']|with_name\(["']python""")
        root = Path(__file__).resolve().parents[1] / "tools"
        found = [f"{p.relative_to(root)}:{i}" for p in sorted(root.rglob("*.py")) if p != root / "kicad_cli/host.py"
                 for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if own.search(line)]
        self.assertEqual(found, [], "use host.require, host.require_native and host.python")


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1",
                     "Set KICAD_INTEGRATION=1 for real installed-KiCad tests")
class InstalledKiCadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = KiCad(log="logs/integration.jsonl")
        demo, name = Path(os.environ.get("KICAD_TEST_DEMO", str(host.share(cls.tool.executable) / "demos/ecc83"))), "ecc83-pp"
        # KiCad for macOS brings no demos: the retained LED board, made by these tools, takes the demo's place there.
        own = sys.platform == "darwin" and "KICAD_TEST_DEMO" not in os.environ and not demo.is_dir()
        if not own and not demo.is_dir():
            raise RuntimeError(f"Installed ECC83 demo missing: {demo}")
        # Retain evidence under build; never modify installed demo originals.
        cls.root = Path(tempfile.mkdtemp(prefix="kicad-tests-", dir=cls._build()))
        cls.design = cls.root / "input"
        if own:
            demo, name = Path(__file__).resolve().parents[1] / "projects/led_test/pcb_routed_r1", "led_test"
            native_copy(demo, cls.design, cls.tool.executable)
        else:
            shutil.copytree(demo, cls.design)
        cls.sch = cls.design / f"{name}.kicad_sch"
        cls.pcb = cls.design / f"{name}.kicad_pcb"
        cls.original = {str(p.relative_to(cls.design)): fingerprint(p)["sha256"]
                        for p in cls.design.rglob("*") if p.is_file()}

    @staticmethod
    def _build():
        Path("build").mkdir(exist_ok=True)
        return "build"

    @classmethod
    def tearDownClass(cls):
        changed = [str(p.relative_to(cls.design)) for p in cls.design.rglob("*")
                   if p.is_file() and str(p.relative_to(cls.design)) in cls.original
                   and fingerprint(p)["sha256"] != cls.original[str(p.relative_to(cls.design))]]
        if changed:
            raise AssertionError(f"Source files changed: {changed}")

    def test_installed_version_and_help(self):
        self.assertTrue(self.tool.inspect()["version"].startswith("10."))

    def check_rules(self, operation, source):
        output = self.root / f"{operation}.json"
        try:
            result = self.tool.execute(operation, source, output)
            self.assertTrue(result["passed"])
        except OperationError as exc:
            # Findings are an expected design failure, not a passing ERC/DRC.
            self.assertEqual(exc.exit_code, 5, str(exc))
            self.assertIn("findings remain", str(exc))
        self.assertIsInstance(json.loads(output.read_text()), dict)
        events = [json.loads(line) for line in self.tool.log.read_text().splitlines()]
        event = [e for e in events if e.get("operation") == operation][-1]
        self.assertIn("findings", event)
        has_findings = event["findings"]["error"] + event["findings"]["warning"] > 0
        self.assertEqual(event["passed"], not has_findings)
        self.assertEqual(event["exit_code"], 5 if has_findings else 0)

    def test_erc_real(self):
        self.check_rules("erc", self.sch)

    def test_drc_real(self):
        self.check_rules("drc", self.pcb)

    def test_bom_real(self):
        result = self.tool.bom(self.sch, self.root / "bom.csv")
        self.assertGreater(result["bom_rows"], 0)

    def test_gerbers_real(self):
        result = self.tool.gerbers(self.pcb, self.root / "gerbers", "F.Cu,B.Cu,F.Mask,B.Mask,F.Silkscreen,Edge.Cuts")
        self.assertEqual(len(result["artifacts"]), 6)

    def test_drill_real(self):
        self.assertTrue(self.tool.drill(self.pcb, self.root / "drill")["artifacts"])

    def test_missing_input_logs_validation_failure(self):
        with self.assertRaises(ValueError):
            self.tool.erc(self.root / "missing.kicad_sch", self.root / "missing.json")
        event = json.loads(self.tool.log.read_text().splitlines()[-1])
        self.assertFalse(event["passed"])

    def test_existing_output_refused(self):
        output = self.root / "stale.csv"
        output.write_text("old result")
        with self.assertRaisesRegex(ValueError, "stale results"):
            self.tool.bom(self.sch, output)
        self.assertEqual(output.read_text(), "old result")

    def test_invalid_native_input_fails_real_cli(self):
        source = self.root / "invalid.kicad_sch"
        source.write_text("This is deliberately invalid, not a generated schematic.")
        with self.assertRaises(OperationError):
            self.tool.erc(source, self.root / "invalid-report.json")
        events = [json.loads(line) for line in self.tool.log.read_text().splitlines()]
        commands = [e for e in events if e["type"] == "command"]
        self.assertNotEqual(commands[-1]["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
