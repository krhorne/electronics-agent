"""tools.report: the page people follow a design on. Each planted fault must be found."""
import contextlib
import html
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from tools import margins, report, report_html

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

    def with_estimates(self, heat="skipped | open board | ", noise="skipped | nothing switches | ", text=None):
        return (text or self.good).replace("| Heat | not started |  |  |", f"| Heat | {heat} |").replace("| Radio noise | not started |  |  |", f"| Radio noise | {noise} |")

    def test_heat_and_radio_noise(self):
        margins.write(self.folder / "heat.json", "°C", {"U1, chip": (125, {"normal": [100, 112], "blocked": 120}), "Beeper": (70, {"normal": 67, "blocked": 72})}, case="open air", solver="tools.thermal")
        order = self.with_step("Order files", "needs you", "do you order?", text=self.with_step("Program", "skipped", "no processor")).replace("- Nothing yet.", "- **Do you order?**")
        for text, want in ((self.with_estimates("done | cool | "), "Heat: done, but no file is linked"), (self.with_estimates("skipped |  | "), "no result or reason"), (self.with_estimates("maybe | x | "), "unknown state"),
                           (self.with_estimates("done | cool | [v](heat.json)"), "Beeper goes over its limit in heat.json"), (order, "Heat: not started, but the order files are needs you"), (order, "Radio noise: not started, but the order"),
                           (self.good.replace("| Radio noise |", "| Radio |"), "must be a table")):
            with self.subTest(want=want):
                self.assertNotEqual(text, self.good)
                self.assertIn(want, self.found(text))
        self.assertIn("complete", self.found(self.with_estimates(text=order)))
        told = self.with_estimates("done | cool | [v](heat.json)").replace("- None written down yet.", "- **Beeper:** too warm with a blocked fan.")
        self.assertIn("complete", self.found(told))
        (self.folder / "heat.json").write_text(json.dumps({"type": "margins", "unit": "°C", "case": "open air", "rows": []}))
        self.assertIn("heat.json: has no values", self.found(told))
        old = self.good.split("## " + report.HEAT)[0] + "## Numbers" + self.good.split("## Numbers")[1]              # a report begun before this section existed
        out = self.found(old)
        self.assertIn("complete", out)
        self.assertIn("says nothing about heat and radio noise yet", out)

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
        (self.folder / "a.kicad_sch").write_text("(kicad_sch)")
        text = self.with_step("Schematic", "done", "drawn", "[f](a.kicad_sch)")
        self.assertIn("How it works: not written", self.found(text))
        self.assertIn("complete", self.found(text.replace(report.UNWRITTEN, "It shines.")))

    def test_a_finished_drawing_has_to_be_on_the_page(self):
        for step, file in (("Schematic", "a.kicad_sch"), ("Board", "a.kicad_pcb")):
            (self.folder / file).write_text(f"({file[2:]})")
            for state in ("done", "needs you"):
                want = f"{step}: {state}, but this page cannot show it: link its .{file[2:]} file in the column Evidence"
                with self.subTest(step=step, state=state):
                    self.assertIn(want + "\n", self.found(self.with_step(step, state, "drawn", "[f](good.json)")) + "\n")
                    self.assertIn(want + " (it is linked in another column)", self.found(self.with_step(step, state, f"[drawn]({file})", "[f](good.json)")))
                    self.assertNotIn("cannot show it", self.found(self.with_step(step, state, "drawn", f"[f]({file})")))
            self.assertNotIn("cannot show it", self.found(self.with_step(step, "in work", "half of it", "[f](good.json)")))
            page, _ = report_html.build(self.folder, kicad=False, bad=[])
            self.assertNotIn("Not shown:", page)
            self.page.write_text(self.with_step(step, "done", "drawn", "[f](good.json)"), encoding="utf-8")
            page, _ = report_html.build(self.folder, kicad=False, bad=[])
            self.assertIn("Not shown:", page)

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


    def test_questions(self):
        got = report.asked("""First a text.

- **How long is the `cable`?** It matters.
  Much.
  - below 3 m (Suggested)
  - [longer](a.md),
    up to 10 m

- **Approval: plan r2.** The [plan](p.md).
  - Risk: heat?
- **Buy an adapter.**
  - 2 A
1. Is it red?
- Nothing else.

And a text after it.
""")
        self.assertEqual([i.strip() if isinstance(i, str) else (i["kind"], i["title"]) for i in got],
                         ["First a text.", ("question", "How long is the cable?"), ("approval", "plan r2"), ("to do", "Buy an adapter."), ("question", "Is it red?"), ("nothing", "Nothing else."), "And a text after it."])
        self.assertEqual(got[1]["text"], "**How long is the `cable`?** It matters. Much.")
        self.assertEqual(got[1]["choices"], [("below 3 m", True), ("[longer](a.md), up to 10 m", False)])
        self.assertEqual((got[2]["choices"], got[2]["below"], got[3]["choices"], got[3]["below"]), ([], ["Risk: heat?"], [], ["2 A"]))
        self.assertEqual(report.asked("- **Two questions.** How long? How wide?")[0]["title"], "Two questions. How long? How wide?")

    def test_planted_faults_in_questions(self):
        ask = lambda text, base=self.good: base.replace("- Nothing yet.", text)  # noqa: E731
        waits = self.with_step("Plan approved", "needs you", "please read the plan")
        (self.folder / "planning").mkdir()
        for text, want in ((ask("- **How long?**\n  - 3 m"), "one choice is none"), (ask("- **How long?**\n  - 3 m\n  - 3 m (suggested)"), "same choice twice"),
                           (ask("- **How long?**\n  - 3 m (suggested)\n  - 4 m (suggested)"), "more than one choice"), (ask("- **Approval: plan r2.** Please."), "must link the files"),
                           (ask("- **Approval: plan r2.** [All](planning)."), "not a folder"), (ask("- **Is the plan good?**", waits), "begins with **Approval")):
            with self.subTest(want=want):
                self.assertIn(want, self.found(text))
        self.assertIn("complete", self.found(ask("- **Approval: plan r2.** The [plan](good.json).", waits)))
        self.assertIn("complete", self.found(ask("- **How long?**\n  - 3 m (suggested)\n  - 4 m")))

    def test_the_step_program(self):
        row = "| Program | ⬜ not started |  |  |\n"
        self.assertIn(row, self.good)
        older = self.good.replace(row, "")                                                           # a report begun before this step stays valid
        out = self.found(older)
        self.assertIn("complete", out)
        self.assertIn('has no step "Program" yet', out)
        self.assertNotIn('has no step "Program" yet', self.found(self.good))
        self.assertIn("Steps: must be", self.found(older.replace("| Board |", row + "| Board |")))        # in another place
        states = {s: "done" for s in report.STEPS if s != "Program"}
        self.assertEqual(report.place(states), (None, False))
        self.assertEqual(report.place({**states, "Program": "not started"}), ("Program", False))
        done = self.with_step("Program", "done", "tested on the PC", "[f](good.json)")
        self.assertIn('no section "## Program"', self.found(done))
        self.assertIn("complete", self.found(done.replace("## Steps", "## Program\n\nLoad it by USB.\n\n## Steps")))
        order = self.with_estimates(text=self.with_step("Order files", "needs you", "do you order?").replace("- Nothing yet.", "- **Do you order?**"))
        self.assertIn("Program: not started, but the order files are needs you", self.found(order))
        self.assertIn("Program: not started", self.found(order.replace("- None written down yet.", "- The program can hang.")))
        self.assertIn("complete", self.found(order.replace("- None written down yet.", "- The program is not finished.")))
        self.assertIn("complete", self.found(self.with_step("Program", "skipped", "no processor", text=order)))

    def test_the_program_on_the_page(self):
        text = self.good.replace("## Steps", "## Program\n\nLoad it by **USB**.\n\n## Steps")
        self.page.write_text(text, encoding="utf-8")
        page = report_html.build(self.folder, False)[0]
        self.assertIn(f'class="stepper" style="--n:{len(report.STEPS)}"', page)
        self.assertEqual(page.count("Load it by <strong>USB</strong>"), 1)
        self.assertLess(page.index('id="board"'), page.index('id="program"'))
        self.assertLess(page.index('id="program"'), page.index('id="simulation"'))
        self.page.write_text(self.good.replace("| Program | ⬜ not started |  |  |\n", ""), encoding="utf-8")
        page = report_html.build(self.folder, False)[0]
        self.assertIn(f'style="--n:{len(report.STEPS) - 1}"', page)
        self.assertNotIn('id="program"', page)

    def test_the_process_and_where_we_are(self):
        marked = lambda text: [l.split("  <-")[0].strip() for l in text.splitlines() if "<- we are here" in l]  # noqa: E731
        (self.folder / "REPORT.md").unlink()
        out = self.run_it("new")[1]
        self.assertEqual(marked(out), ["1. Requirements"])
        self.assertEqual(out.count("STOP:"), 3)
        self.assertIn((self.folder / "REPORT.html").as_posix(), out)
        self.assertTrue((self.folder / "REPORT.html").is_file())                                      # the path that the user is given leads somewhere
        states = {s: "done" for s in report.STEPS}
        for step, state, want in (("Requirements", "needs you", "STOP: you answer my questions"), ("Simulation", "in work", "2. Parts, calculations, simulation"), ("Plan review", "not started", "3. A second engineer reviews the plan"),
                                  ("Plan approved", "needs you", "STOP: you approve the plan, or say what to change"), ("Board", "needs you", "4. Schematic, board, checks, board review, program, order files"),
                                  ("Program", "in work", "4. Schematic, board, checks, board review, program, order files"),
                                  ("Order files", "needs you", "STOP: you decide about the order, and place it yourself"), ("Built and measured", "not started", "5. First switch-on, measured together"), (None, None, None)):
            with self.subTest(step=step):
                text = self.good
                for s in report.STEPS:
                    now = "done" if step is None or report.STEPS.index(s) < report.STEPS.index(step) else state if s == step else "not started"
                    text = text.replace(f"| {s} | ⬜ not started |", f"| {s} | {now} |")
                self.page.write_text(text, encoding="utf-8")
                self.assertEqual(marked(self.run_it("process")[1]), [want] if want else [])
        self.assertIn("All steps are finished", self.run_it("process")[1])
        self.assertEqual(report.place(states), (None, False))
        self.assertEqual([s for _, steps in report.PHASES for s in steps], list(report.STEPS))
        self.page.unlink()
        self.assertEqual(self.run_it("process")[0], 1)


class PageTests(unittest.TestCase):
    """REPORT.html"""

    def test_answers(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "lamp"
            folder.mkdir()
            (folder / "CURRENT.md").write_text("x")
            (folder / "plan.md").write_text("the plan")
            text = self.make(folder)
            self.assertNotIn("<form id=", report_html.build(folder, False)[0])                        # nothing to answer
            text = text.replace("- Nothing yet.", '- **Is "it" <b>red</b>?**\n  - yes" onclick="alert(1) (suggested)\n  - no\n- **Approval: plan r2.** The [plan](plan.md).\n- **Buy a plug.**')
            text = text.replace("| Plan approved | not started |  |", "| Plan approved | needs you | please read it |")
            (folder / "REPORT.md").write_text(text, encoding="utf-8")
            page = report_html.build(folder, False)[0]
            form = page.split('<form id="answers"')[1].split("</form>")[0]
            self.assertEqual((form.count('type="radio"'), form.count("<textarea"), form.count('class="ask"')), (4, 4, 3))
            self.assertNotRegex(form, r"\schecked")                                                   # nothing is chosen for the user
            self.assertEqual(form.count(" data-suggested"), 1)
            self.assertIn('data-project="lamp"', form)
            self.assertIn(f'data-files="plan.md (SHA-256 {report_html.sha(folder / "plan.md")[:12]})"', form)
            approval = form.split('data-kind="approval"')[1].split('class="ask"')[0]
            self.assertIn('value="I approve"', approval)
            self.assertNotIn("data-suggested", approval)
            self.assertIn('data-title="Is &quot;it&quot; &lt;b&gt;red&lt;/b&gt;?"', form)
            self.assertIn('value="yes&quot; onclick=&quot;alert(1)"', form)
            self.assertEqual(page.count("<script"), 1)
            self.assertIn("form-action 'none'", page)
            (folder / "plan.md").write_text("another plan")
            self.assertNotIn(form.split("SHA-256 ")[1][:12], report_html.build(folder, False)[0])      # another plan, another fingerprint

    def test_the_stops_on_the_page(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            text = self.make(folder, [("Requirements", "clear", "[f](REPORT.md)")]).replace("| Plan approved | not started |", "| Plan approved | needs you |")
            (folder / "REPORT.md").write_text(text, encoding="utf-8")
            page = report_html.build(folder, False)[0]
            self.assertEqual(page.count('aria-current="step"'), 1)
            self.assertIn('aria-current="step" title="Parts and calculations: not started"', page)
            stops = page.split('<ul class="stops"')[1].split("</ul>")[0]
            self.assertEqual([stops.count(w) for w in ("passed", "waits for you now", "still to come")], [1, 1, 1])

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

    def test_heat_on_the_page(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            board = folder / "a.kicad_pcb"
            board.write_text("(kicad_pcb)")
            part = lambda: report_html.build(folder, False)[0].split('<section id="heat-and-radio-noise">')[1].split("</section>")[0]  # noqa: E731
            text = self.make(folder, [("Board", "drawn", "[b](a.kicad_pcb)")])
            self.assertEqual(part().count("Not run yet."), 2)
            margins.write(folder / "heat.json", "°C", {"U1 <b>": (125, {"normal": [100, 112], "blocked": 123}), "Beeper": (70, {"normal": 67, "blocked": 72}), "Case": (None, {"normal": 60}), "D1": (60, {"normal": 60})}, files=[board], note="Room 50 °C.", case="a <small> box", solver="tools.thermal")
            margins.write(folder / "noise.json", "dB", {"As drawn": (0, {"table": 5}), "With C9": (0, {"table": -12})}, solver="Solver <9>")
            (folder / "heat.svg").write_text("<svg/>")
            text = text.replace("| Heat | not started |  |  |", "| Heat | done | warm | [v](heat.json), [Hot board](heat.svg) |").replace("| Radio noise | not started |  |  |", "| Radio noise | done | near | [v](noise.json) |")
            (folder / "REPORT.md").write_text(text, encoding="utf-8")
            got = part()
            for want in ("100 to 112", "2 °C left", "2 °C over", "exactly at the limit", "no limit", "Room 50 °C.", "5 dB over", "12 dB left", "+5", "-12", "U1 &lt;b&gt;", 'alt="Hot board"', "made for the board linked here"):
                self.assertIn(want, got)
            self.assertIn("Calculated for: a &lt;small&gt; box. Another case", got)
            self.assertNotIn("Open air only", got)
            self.assertIn("our own 3D heat solver (tools.thermal), not a commercial program", got)
            self.assertIn("<b>Run with</b> Solver &lt;9&gt;. Date: 20", got)
            heat = json.loads((folder / "heat.json").read_text(encoding="utf-8"))
            (folder / "heat.json").write_text(json.dumps({**heat, "case": "Open air"}))
            self.assertIn("If you want to put it into one, even later, say so first: it needs a new heat study", part())
            board.write_text("(kicad_pcb changed)")
            self.assertIn("made for another board than the one linked here", part())
            for old, new, want in (("[v](heat.json), ", "", "Case not recorded"), ("| Heat | done |", "| Heat | skipped |", "Open air only")):
                (folder / "REPORT.md").write_text(text.replace(old, new), encoding="utf-8")
                self.assertIn(want, part())
            (folder / "REPORT.md").write_text(text.split("## " + report.HEAT)[0] + "## Numbers" + text.split("## Numbers")[1], encoding="utf-8")
            self.assertIn("says nothing about it yet", part())                                       # not "not run": nobody knows

    def test_a_3d_view_is_shown_in_the_page(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "secret.js").write_text("OUTSIDE")
            folder = Path(temp) / "project"
            (folder / "view").mkdir(parents=True)
            text = self.make(folder)
            (folder / "view/data.js").write_text('const D="</script><b>";', encoding="utf-8")
            (folder / "view/index.html").write_text('<link rel="stylesheet" href="https://fonts.example/x.css"><h1>Air "here"</h1><script src="data.js"></script><script src="https://example.com/a.js"></script>'
                                                    '<script src="../../secret.js"></script><script>go()</script>', encoding="utf-8")
            (Path(temp) / "other.html").write_text("OUTSIDE")
            for link, there in (("view/index.html", 1), ("../other.html", 0), ("https://example.com/index.html", 0), ("view/none.html", 0)):
                (folder / "REPORT.md").write_text(text.replace("| Heat | not started |  |  |", f"| Heat | done | warm | [Air in 3D]({link}) |"), encoding="utf-8")
                page = report_html.build(folder, False)[0]
                self.assertEqual(page.count("<iframe"), there, link)
                self.assertEqual(page.count("<script"), 1)                                           # the view's scripts are text of its frame, not of this page
                self.assertNotIn("OUTSIDE", page)
                if there:
                    frame = html.unescape(re.search(r'<iframe sandbox="allow-scripts" title="Air in 3D" srcdoc="([^"]*)">', page)[1])
                    self.assertEqual(frame, '<h1>Air "here"</h1><script>const D="<\\/script><b>";</script><script>go()</script>')

    def test_animations_have_a_section(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "project"
            (folder / "view").mkdir(parents=True)
            text = self.make(folder)
            (folder / "view/data.js").write_text("const D=1;", encoding="utf-8")
            (folder / "view/index.html").write_text('<h1>It moves</h1><script src="data.js"></script>', encoding="utf-8")
            (folder / "REPORT.md").write_text(text.replace("## Risks", "## Animations\n\n- [Shaken](view/index.html): slowed down\n- [Gone](view/none.html)\n\n## Risks"), encoding="utf-8")
            page = report_html.build(folder, False)[0]
            self.assertEqual(page.count("<iframe"), 1)
            self.assertNotIn("srcdoc=\"", page)                                                      # filled by the script when it comes on the screen
            self.assertEqual(html.unescape(re.search(r'title="Shaken" data-page="([^"]*)">', page)[1]), "<h1>It moves</h1><script>const D=1;</script>")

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
            for want in ("100 mV over (8%)", "no result at hot", "x &lt; y", "Voltage at OUT, over time", "Current from VIN, over time", "Voltage at OUT, over frequency", "<b>M1</b>", "By hand", "our own", "Not in it: 1 part, and why", "A plug", "1 of 2 values break a limit"):
                self.assertIn(want, page)
            self.assertIn(": 5 V", page.split('aria-label="Voltage at OUT, over time')[1].split("</svg>")[0])         # the one-point spike is still drawn
            self.assertLess(len(page), 300_000)

    def test_what_is_in_the_simulation_and_what_is_not(self):
        self.assertEqual(report_html.kinds(["R1", "R2", "R3", "R10", "C2", "C1", "XY", "Z9"]), {"Capacitors": "C1, C2", "Resistors": "R1 to R3, R10", "Other parts": "XY", "Other parts (Z)": "Z9"})
        self.assertEqual(report_html.sentences("Made from 2.5 V (p. 5. See there). Good. It does not show ripple"), ["Made from 2.5 V (p. 5. See there).", "Good.", "It does not show ripple"])
        buck = {"origin": "authored", "basis": "authored: averaged <buck> from the data sheet SLUSFL8 (0.8 V reference p5, 0.7 ohm switch p5, 1.23 V enable p5, 2.3 ms soft start, 96 % duty, 2 A valley limit, 0.7 A reverse); more. Limits from p13. Does not show ripple."}
        vendor = {"origin": "vendor_evidence", "basis": "TI, file a.lib"}
        runs = {"Steady": {"modelled": ["R1", "U1"], "excluded": {"J1": "Plug; a fixture", "TP1": "test point"}, "models": {"BUCK": buck, "OPA": vendor}},
                "Signals": {"modelled": ["R2"], "excluded": {"R1": "in the other run", "U1": "in the other run", "J1": "Plug; a fixture", "TP1": "test point"}, "models": {"BUCK": buck}}}
        got = report_html.coverage(runs)
        for want in ("In it: 3 of 5 parts", "Not in it: 2 parts, and why", "Plug; a fixture", "A fixture is a stand-in", "Test point", "<b>BUCK:</b> Does not show ripple.", "Models: 1 of 2 are our own", "the maker&#x27;s" if "&#x27;" in got.split("OPA")[1][:200] else "the maker's",
                     "Averaged &lt;buck&gt; from the data sheet SLUSFL8<details>", "<li>Limits from p13.</li>"):
            self.assertIn(want, got)
        self.assertNotIn("in the other run", got)                                                    # R1 and U1 are simulated, only not in each run
        self.assertEqual((got.count("<b>BUCK</b>"), got.count("Does not show ripple")), (1, 1))      # said once, not once for each run
        self.assertEqual(report_html.coverage({"x": None, "y": {}}), "")
        self.assertIn("do not record which parts", report_html.coverage({"x": {"excluded": {"J1": "a plug"}}}))

    def test_what_ran_it(self):
        new = {"engine": "ngspice-45.2", "date": "2026-12-27"}
        self.assertIn("ngspice 45.2, the free circuit simulator that comes with KiCad, started by tools.simulation. Date: 2026-12-27.", report_html.ran([new, new]))
        self.assertIn("Date: 2026-12-26 to 2026-12-27.", report_html.ran([new, {**new, "date": "2026-12-26"}]))
        self.assertIn("(not recorded in every file)", report_html.ran([new, {"engine": "ngspice-45.2"}]))
        self.assertIn("Date not recorded.", report_html.ran([{"engine": "ngspice-45.2"}]))
        self.assertEqual(report_html.ran([{}, {"engine": None}]), '<p class="ran"><b>Run with:</b> not recorded.</p>')
        both = report_html.ran([new, {**new, "engine": "ngspice-46"}, {}])
        for want in ("ngspice 45.2", "ngspice 46", "not recorded in 1 of 3 files"):
            self.assertIn(want, both)

    def test_many_runs_have_a_table(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "CURRENT.md").write_text("x")
            for name, parts in (("a", ["R1", "R2"]), ("b", ["R2"])):
                (folder / f"{name}.json").write_text(json.dumps({"passed": True, "corners": {f"a long name of corner {n}": {} for n in range(6)}, "coverage": {"modelled": parts, "excluded": {}, "models": {}},
                                                                 "measures": {"v": {"unit": "V", "bounds": {"max": 2}, "values": {"a long name of corner 1": 1}, "passed": True}}}))
            self.make(folder, [("Simulation", "ran", "[steady](a.json), [signals](b.json)")])
            page = report_html.build(folder, False)[0].split('<section id="simulation">')[1].split("</section>")[0]
            for want in ("The 2 runs", '<a href="#run-1">Steady</a>', '<h3 id="run-2">Signals</h3>', "only R2", "The 6 corners", "In it: 2 of 2 parts"):
                self.assertIn(want, page)

    @unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "needs KiCad")
    def test_the_led_report_with_kicad(self):
        page, missing = report_html.build(ROOT / "projects" / "led_test")
        self.assertEqual(missing, [])
        self.assertEqual((page.count("data:image/png"), page.count("data:image/svg+xml")), (1, 3))
        for want in ("40 × 25 mm", "made for the board linked here", "made for the schematic linked here", "all 4 values stay within their limits", "Voltage at LED_A"):
            self.assertIn(want, page)


if __name__ == "__main__":
    unittest.main()
