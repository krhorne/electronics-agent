"""AGENTS.md is all that some AIs read by themselves: it must hold the whole process, in the right order, with the three stops."""
from pathlib import Path
import re
import unittest

from tools import report

ROOT = Path(__file__).resolve().parents[1]


def section(name, title):
    return (ROOT / name).read_text(encoding="utf-8").split(f"\n## {title}\n")[1].split("\n## ")[0]


class ProcessTests(unittest.TestCase):
    def in_order(self, text, marks):
        at = [text.find(m) for m in marks]
        self.assertNotIn(-1, at, [m for m, i in zip(marks, at) if i < 0])
        self.assertEqual(at, sorted(at), marks)

    def test_every_step_of_the_report_with_the_stops_between(self):
        marks = [f"**{s}:**" for s in report.STEPS]
        for stop, before in (("**STOP 1:", "Parts and calculations"), ("**STOP 2:", "Plan approved"), ("**STOP 3:", "Built and measured")):
            marks.insert(marks.index(f"**{before}:**"), stop)
        self.in_order(section("AGENTS.md", "Design workflow"), marks)

    def test_steps_are_numbered_without_a_gap(self):
        numbers = [int(n) for n in re.findall(r"^(\d+)\. ", section("AGENTS.md", "Design workflow"), re.M)]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    def test_the_standards_have_the_same_order(self):
        self.in_order(section("docs/engineering-standards.md", "Engineering Workflow"),
                      ["ask the user", "structured calculations", "Simulate", "independent review", "approval before native design", "Generate a KiCad schematic", "Run DRC"])

    def test_the_other_files_point_to_it(self):
        for name in ("CLAUDE.md", "GEMINI.md"):
            self.assertIn('"Design workflow" in AGENTS.md', (ROOT / name).read_text(encoding="utf-8"), name)

    def test_the_user_is_told_the_process_and_asked_who_reviews(self):
        self.assertIn("tools.report process", section("AGENTS.md", "Design workflow"))
        self.assertIn("offer the user the choice", section("AGENTS.md", "Engineering Decision Ownership"))
        self.assertIn("(suggested)", section("AGENTS.md", "Reporting"))

    def test_codex_reads_all_of_it(self):
        self.assertLess((ROOT / "AGENTS.md").stat().st_size, 32 * 1024, "Codex stops reading at 32 KiB (developers.openai.com/codex/guides/agents-md, 2026-12-27)")


if __name__ == "__main__":
    unittest.main()
