"""tools.report: the page people follow a design on. Each planted fault must be found."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools import report

ROOT = Path(__file__).resolve().parents[1]


class ReportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "lamp"
        self.folder.mkdir()
        (self.folder / "CURRENT.md").write_text("x")
        (self.folder / "good.json").write_text(json.dumps({"passed": True}))
        (self.folder / "bad.json").write_text(json.dumps({"passed": False}))
        self.assertEqual(self.run_it("new")[0], 0)
        self.page = self.folder / "REPORT.md"
        text = self.page.read_text(encoding="utf-8")
        self.good = text.replace("(what this is, where it stands and what comes next, in two or three sentences)", "A lamp.")

    def run_it(self, what):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = report.main([what, str(self.folder)])
        return code, out.getvalue()

    def with_step(self, name, state, result="", evidence="", text=None):
        old = f"| {name} | ⬜ not started |  |  |"
        self.assertIn(old, text or self.good)
        return (text or self.good).replace(old, f"| {name} | {state} | {result} | {evidence} |")

    def found(self, text):
        self.page.write_text(text, encoding="utf-8")
        code, out = self.run_it("check")
        self.assertEqual(code, int("complete, and every link" not in out))
        return out

    def test_a_new_page_only_lacks_its_summary(self):
        self.assertEqual(self.run_it("check"), (1, "In short: not written yet\n"))
        self.assertIn("complete", self.found(self.good))

    def test_a_page_is_never_written_over(self):
        self.page.write_text("mine", encoding="utf-8")
        self.assertEqual(self.run_it("new")[0], 1)
        self.assertEqual(self.page.read_text(encoding="utf-8"), "mine")

    def test_symbols_and_progress(self):
        text = self.with_step("Requirements", "done", "12 V in", "[file](good.json)")
        self.assertIn("complete", self.found(self.with_step("Simulation", "skipped", "no numbers to prove", text=text)))
        got = self.page.read_text(encoding="utf-8")
        self.assertIn("| Requirements | ✅ done | 12 V in |", got)
        self.assertIn(f"1 of {len(report.STEPS)} steps done, 1 skipped. Next: **Parts and calculations**.", got)
        self.found(got)
        self.assertEqual(self.page.read_text(encoding="utf-8"), got)                            # a second run changes nothing

    def test_planted_faults(self):
        row = lambda table, cells: self.good.replace("| " + " | ".join(["---"] * len(report.TABLES[table])) + " |\n\n## " + {"Numbers": "Decisions", "Decisions": "Risks"}[table],  # noqa: E731
                                                     "| " + " | ".join(["---"] * len(cells)) + " |\n| " + " | ".join(cells) + " |\n\n## " + {"Numbers": "Decisions", "Decisions": "Risks"}[table])
        for text, want in (
                (self.with_step("Schematic", "done", "drawn"), "no file is linked"),
                (self.with_step("Schematic", "done", "", "[f](good.json)"), "no result"),
                (self.with_step("Schematic", "done", "drawn", "[f](bad.json)"), "did not pass"),
                (self.with_step("Schematic", "done", "drawn", "[f](gone.json)"), "link to nothing: gone.json"),
                (self.with_step("Schematic", "nearly", "drawn"), "state 'nearly'"),
                (self.with_step("Simulation", "skipped"), "no result or reason"),
                (self.with_step("Plan approved", "needs you", "please read the plan"), "waits for the user"),
                (self.with_step("Order files", "done", "made", "[f](good.json)"), "not reviewed"),
                (self.good.replace("| Simulation |", "| Guessing |"), "in this order"),
                (self.good.replace("## Risks", "## Rest"), "section missing: Risks"),
                (row("Numbers", ["Current", "20 mA", "19 mA", "", "not yet", "[f](good.json)"]), "empty cell"),
                (row("Numbers", ["Current", "20 mA", "19 mA", "not yet", "not yet", ""]), "no file is linked"),
                (row("Decisions", ["2026-01-01", "Two layers", "cheaper", "four layers", ""]), "empty cell")):
            with self.subTest(want=want):
                self.assertNotEqual(text, self.good)
                self.assertIn(want, self.found(text))
        self.assertIn("complete", self.found(row("Numbers", ["Current", "20 mA", "19 mA", "not yet", "not yet", "[f](good.json)"])))

    def test_the_reports_in_this_repository(self):
        pages = list((ROOT / "projects").glob("*/REPORT.md"))
        self.assertTrue(pages)
        for page in pages:
            text = page.read_text(encoding="utf-8")
            self.assertEqual(report.problems(text, page.parent), [], page)
            self.assertEqual(report.finished(text), text, page)

    def test_the_rule_is_in_agents_md(self):
        self.assertIn("## Reporting", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
