"""tools.report: the page people follow a design on. Each planted fault must be found."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import report, report_html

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
            code = report.main([what, str(self.folder), "--without-kicad"])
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

    def test_every_project_has_a_report(self):
        for folder in (ROOT / "projects").iterdir():
            if folder.is_dir():
                self.assertTrue((folder / "REPORT.md").is_file(), folder)
        self.page.unlink()
        code, out = self.run_it("check")
        self.assertEqual((code, "has no report" in out), (1, True))

    def test_every_agent_is_told(self):
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("REPORT.md", text)
            self.assertRegex(text, r"after\s+every\s+step")

    def test_how_it_works_is_needed_with_the_schematic(self):
        text = self.with_step("Schematic", "done", "drawn", "[f](good.json)")
        self.assertIn("How it works: not written", self.found(text))
        self.assertIn("complete", self.found(text.replace(report.UNWRITTEN, "It shines.")))

    def test_a_report_older_than_the_project(self):
        git = lambda *a: subprocess.run(["git", "-C", str(self.folder), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *a], check=True, capture_output=True)  # noqa: E731
        self.page.write_text(self.good, encoding="utf-8")
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "a")
        self.assertEqual(report.behind(self.folder), [])
        (self.folder / "ideas").mkdir()
        (self.folder / "ideas" / "x.md").write_text("an idea has its own page")
        self.assertEqual(report.behind(self.folder), [])
        (self.folder / ".DS_Store").write_text("the Finder's")
        self.assertEqual(report.behind(self.folder), [])
        (self.folder / "good.json").write_text(json.dumps({"passed": True, "new": 1}))
        before, after = self.page.stat().st_mtime - 60, self.page.stat().st_mtime + 60
        os.utime(self.folder / "good.json", (before, before))
        self.assertEqual(report.behind(self.folder), [])                                            # an old change that nobody committed
        os.utime(self.folder / "good.json", (after, after))
        self.assertEqual(report.behind(self.folder), ["good.json"])                                 # changed, not committed
        self.assertIn("older than 1 file", self.run_it("check")[1])
        git("add", "good.json")
        self.assertEqual(report.behind(self.folder), ["good.json"])
        git("commit", "-qm", "b")
        self.assertEqual(report.behind(self.folder), ["good.json"])                                 # committed without the report
        self.page.write_text(self.good + "\n- 2026-01-02: more.\n", encoding="utf-8")
        later = (self.folder / "good.json").stat().st_mtime + 5
        os.utime(self.page, (later, later))
        self.assertEqual(report.behind(self.folder), [])
        os.utime(self.folder / "good.json", (later + 5, later + 5))
        git("rm", "-q", "--cached", "good.json")
        self.assertEqual(report.behind(self.folder), ["good.json"])                                 # both changed: the later one counts


class PageTests(unittest.TestCase):
    """REPORT.html"""

    def test_quantities(self):
        for text, want in (("3 mA", [(3e-3, "A")]), ("2.60 to 3.34 mA", [(2.6e-3, "A"), (3.34e-3, "A")]), ("5 V ± 5 %", [(4.75, "V"), (5.25, "V")]), ("−20 to 70 °C", [(-20, "°C"), (70, "°C")]),
                           ("1,500 ohm", [(1500, "Ω")]), ("3,3 V", []), ("R12 is 4k7", []), ("12 V, 1.5 kΩ", [(12, "V"), (1500, "Ω")]), ("4.9–5.1 V", [(4.9, "V"), (5.1, "V")]), ("not yet", []),
                           ("0.21 µV/V", [(0.21e-6, "V/V")]), ("53.9° at worst", [(53.9, "°")])):
            with self.subTest(text=text):
                got = report_html.quantities(text)
                self.assertEqual([u for _, u in got], [u for _, u in want])
                for (a, _), (b, _) in zip(got, want):
                    self.assertAlmostEqual(a, b, delta=1e-9 * max(1, abs(b)))

    def test_limits(self):
        for text, want in (("at most 5 mA, the bound in the README", (None, 5e-3, "A")), ("≥ 10 kΩ", (1e4, None, "Ω")), ("4.9 to 5.1 V", (4.9, 5.1, "V")), ("at least 3 V, at most 5 V", (3, 5, "V")), ("5 A max", (None, 5, "A")),
                           ("not more than 2 W at 70 °C", (None, 2, "W")), ("not less than 2 W", (2, None, "W")), ("no limit was given", None), ("3 mA", None), ("up to 5 A", None)):
            with self.subTest(text=text):
                self.assertEqual(report_html.limits(text), want)

    def test_margins(self):
        margin = lambda *cells: report_html.margin(["x", *cells, ""])  # noqa: E731
        self.assertEqual(margin("at most 5 mA", "3 mA", "2.6 to 4 mA", "not yet"), ("good", "1 mA left (20%), simulated"))
        self.assertEqual(margin("at most 5 mA", "3 mA", "4 mA", "4.8 mA"), ("tight", "200 µA left (4%), measured"))
        self.assertEqual(margin("at most 5 mA", "6 mA", "not run", "not yet"), ("bad", "1 mA over the limit (20%), calculated"))
        self.assertEqual(margin("4.9 to 5.1 V", "5.05 V", "not run", "not yet"), ("good", "50 mV left (50%), calculated"))
        self.assertEqual(margin("at most 85 °C", "80 °C", "not run", "not yet"), ("good", "5 °C left, calculated"))
        self.assertEqual(margin("no limit was given", "3 mA", "", "")[0], "none")
        self.assertEqual(report_html.over(["x", "at most 5 mA", "6 mA", "5 mA", "not yet", ""]), ["calculated"])

    def make(self, folder, steps=(), numbers=(), extra=""):
        text = report.template("lamp").replace("(what this is, where it stands and what comes next, in two or three sentences)", "A lamp." + extra)
        for name, result, evidence in steps:
            text = text.replace(f"| {name} | not started |  |  |", f"| {name} | done | {result} | {evidence} |")
        dashes = "| " + " | ".join(["---"] * 6) + " |\n"
        text = text.replace(dashes, dashes + "".join("| " + " | ".join(r) + " |\n" for r in numbers)).replace(report.UNWRITTEN, "It shines.")
        (folder / "REPORT.md").write_text(text, encoding="utf-8")
        return text

    def test_evidence_of_an_older_board_and_a_value_over_its_limit(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "CURRENT.md").write_text("x")
            board = folder / "a.kicad_pcb"
            board.write_text("(kicad_pcb)")
            check = lambda: (folder / "check.json").write_text(json.dumps({"passed": True, "board": {"path": "C:\\x\\a.kicad_pcb", "sha256": report_html.sha(board)}}))  # noqa: E731
            check()
            text = self.make(folder, [("Board", "drawn", "[b](a.kicad_pcb)"), ("Board checks", "fine", "[c](check.json)")], [("Current", "at most 5 mA", "3 mA", "4 mA", "not yet", "[c](check.json)")])
            self.assertEqual(report.problems(text, folder), [])
            self.assertIn("made for the board linked here", report_html.build(folder, False)[0])
            board.write_text("(kicad_pcb changed)")
            self.assertIn("made for another file than a.kicad_pcb", " ".join(report.problems(text, folder)))
            page = report_html.build(folder, False)[0]
            self.assertIn("made for another board file", page)
            self.assertIn("The check found faults", page)
            check()
            over = text.replace("| 4 mA |", "| 7 mA |")
            self.assertIn("the simulated value breaks the limit", " ".join(report.problems(over, folder)))
            told = over.replace("- None written down yet.", "- **Current:** 7 mA is over the limit; it needs a smaller lamp.")
            self.assertEqual(report.problems(told, folder), [])
            (folder / "REPORT.md").write_text(told, encoding="utf-8")
            self.assertIn("2 mA over the limit", report_html.build(folder, False)[0])                # told, but still red

    def test_text_cannot_become_code(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "CURRENT.md").write_text("x")
            self.make(folder, extra=" <script>alert(1)</script> [a](javascript:alert(2)) [b](data:text/html,x) [c](notes.md) [d](https://example.com/x?a=1&b=2) **bold** `**code**`")
            page, missing = report_html.build(folder, False)
            self.assertEqual(page.count("<script"), 1)
            self.assertIn("&lt;script&gt;alert(1)", page)
            self.assertNotIn('href="javascript:', page)
            self.assertNotIn('href="data:', page)
            self.assertIn('<a href="notes.md">c</a>', page)
            self.assertIn('href="https://example.com/x?a=1&amp;b=2"', page)
            self.assertIn("<strong>bold</strong> <code>**code**</code>", page)
            self.assertNotRegex(page, r'(?:src|url)\s*[=(]\s*["\']?https?:')                         # nothing is loaded from outside
            self.assertTrue(missing)

    def test_pictures_and_results_of_other_tools(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "CURRENT.md").write_text("x")
            for name in ("blocks.svg", "loop.png"):
                (folder / name).write_text(name)
            (folder / "loop.json").write_text(json.dumps({"margin": 60}))
            text = self.make(folder, [("Simulation", "The loop is stable", "[numbers](loop.json), [the loop](loop.png)")]).replace("It shines.", "It shines.\n\n![Block diagram](blocks.svg)")
            (folder / "REPORT.md").write_text(text, encoding="utf-8")
            page = report_html.build(folder, False)[0]
            self.assertEqual((page.count('alt="Block diagram"'), page.count('alt="the loop"')), (1, 1))
            self.assertIn('Results: <a href="loop.json">numbers</a>', page)
            self.assertIn("link to nothing: gone.png", report.problems(text.replace("blocks.svg", "gone.png"), folder))

    def test_scales(self):
        self.assertEqual([round(10 ** t) for t in report_html.ticks(3.0, 4.4, True)], [1000, 2000, 5000, 10000, 20000])
        self.assertEqual(report_html.ticks(0, 6, True), [0, 1, 2, 3, 4, 5, 6])
        self.assertEqual([round(t, 3) for t in report_html.ticks(0, 1.1, False)], [0, 0.5, 1])
        self.assertEqual([report_html.show(*x) for x in ((0.5, "dB"), (-0.5, "dBV"), (2.1e-7, "V/V"), (45, "°"), (7e-7, "V/√Hz"))], ["0.5 dB", "-0.5 dBV", "0.21 µV/V", "45°", "700 nV/√Hz"])
        self.assertEqual(report_html.signal("Gain [dB]"), ("Gain", "dB", 1))

    def test_simulation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "CURRENT.md").write_text("x")
            (folder / "run").mkdir()
            corners = {"nominal": 1.0, "hot": 1.3}
            for name, size in corners.items():
                spike = [size * (5 if n == 5000 else 1) for n in range(10000)]
                (folder / "run" / f"{name}.vectors.json").write_text(json.dumps({"analyses": [
                    {"id": "start", "type": "tran", "x": [n * 1e-6 for n in range(10000)], "vectors": {"v(n_out)": spike, "vin#branch": [-v for v in spike]}},
                    {"id": "gain", "type": "ac", "x": [1, 10, 100, 1000], "vectors": {"v(n_out)": [[1, 0], [0, 1], [0.1, 0], [0, 0]]}}]}))
            results = {"passed": False, "corners": {k: {} for k in corners}, "failed_measures": ["v_out"], "coverage": {"models": {"M1": {"basis": "authored: by hand"}}, "excluded": {"J1": "a plug"}},
                       "measures": {"v_out": {"unit": "V", "bounds": {"max": 1.2}, "values": corners, "errors": {}, "passed": False, "requirement": "x < y"},
                                    "gone": {"unit": "V", "bounds": {"min": 1}, "values": {}, "errors": {"hot": "corner simulation failed"}, "passed": False, "requirement": ""}}}
            (folder / "run" / "results.json").write_text(json.dumps(results))
            self.make(folder, [("Simulation", "ran", "[r](run/results.json)")])
            page = report_html.build(folder, False)[0]
            for want in ("100 mV over (8%)", "no result at hot", "x &lt; y", "Voltage at OUT, over time", "Current from VIN, over time", "Voltage at OUT, over frequency", "Model M1: authored: by hand.", "Not simulated: J1 (a plug).", "1 of 2 values break a limit"):
                self.assertIn(want, page)
            self.assertIn(": 5 V", page.split('aria-label="Voltage at OUT, over time')[1].split("</svg>")[0])         # the one-point spike is still drawn
            self.assertLess(len(page), 300_000)

    @unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "needs KiCad")
    def test_the_led_report_with_kicad(self):
        page, missing = report_html.build(ROOT / "projects" / "led_test")
        self.assertEqual(missing, [])
        self.assertEqual((page.count("data:image/png"), page.count("data:image/svg+xml")), (1, 3))
        for want in ("40 × 25 mm", "made for the board linked here", "made for the schematic linked here", "all 4 values stay within their limits", "Voltage at LED_A"):
            self.assertIn(want, page)


if __name__ == "__main__":
    unittest.main()
