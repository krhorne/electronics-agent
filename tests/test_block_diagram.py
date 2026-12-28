"""tools.block_diagram: the text of a block diagram becomes a drawing, or a fault that names the line. Nothing is left out silently."""
import contextlib
import io
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from tools import block_diagram as b, report, report_html

ROOT = Path(__file__).resolve().parents[1]
LAMP = """flowchart LR
    plug(["12 V adapter"]) ==> J1["J1<br/>round socket"] ==> U1["U1<br/>converter, 4 to 11.5 V"]
    %% a remark
    U1 ==> U2["<b>U2</b><br/>processor"]
    sensor(["Sensor"]) -->|"0 to 3 V"| U2;
    U2 -.->|speed| U1
    U2 <--> pc(["PC"])
"""


BOARD = """(kicad_pcb
  (footprint "plug" (layer "F.Cu") (at 14 20 90) (property "Reference" "J1" (at 0 0)) (fp_rect (start -4 -4) (end 4 4) (layer "F.CrtYd")))
  (footprint "chip" (layer "F.Cu")
    (at 60 12) (property "Reference" "U1" (at 0 0)))
  (footprint "chip" (at 60 38) (fp_text reference "U2" (at 0 0)))
  (gr_rect (start 10 0) (end 90 50) (layer "Edge.Cuts")))
"""


class BlockDiagramTests(unittest.TestCase):
    def test_parse(self):
        plan = b.parse(LAMP)
        self.assertTrue(plan["across"])
        self.assertEqual(plan["boxes"]["plug"], {"lines": ["12 V adapter"], "outside": True})
        self.assertEqual(plan["boxes"]["U2"], {"lines": ["U2", "processor"], "outside": False})
        self.assertEqual(plan["arrows"], [("plug", "J1", "power", False, ""), ("J1", "U1", "power", False, ""), ("U1", "U2", "power", False, ""), ("sensor", "U2", "signal", False, "0 to 3 V"),
                                          ("U2", "U1", "control or data", False, "speed"), ("U2", "pc", "signal", True, "")])
        self.assertEqual([a[:2] for a in b.parse("flowchart TB\na & b --> c & d")["arrows"]], [("a", "c"), ("a", "d"), ("b", "c"), ("b", "d")])
        self.assertEqual([a[2] for a in b.parse("graph TD\na ===> b\nb ---> c\nc -..-> d")["arrows"]], ["power", "signal", "control or data"])

    def test_planted_faults(self):
        for text, want in (("", "the first line must be"), ("flowchart RL\na --> b", "the first line must be"), ("flowchart LR", "no arrows"), ("flowchart LR\na --> b\nc", "no arrow leads to or from c"),
                           ("flowchart LR\na --> ", "line 2 cannot be read"), ("flowchart LR\na -- b", "line 2 cannot be read"), ("flowchart LR\na --> b[4 V (max)]", "needs quotation marks"), ("flowchart LR\na{x} --> b", "line 2 cannot be read"),
                           ("flowchart LR\na --> end", "GitHub would not draw it"), ("flowchart LR\na --> a", "leads to itself"), ('flowchart LR\na["x"] --> b\na["y"] --> b', "two different labels"), ('flowchart LR\na[""] --> b', "empty label"),
                           ("flowchart LR\nsubgraph x\na --> b\nend", '"subgraph" is not drawn'), ("flowchart LR\na --> b\nstyle a fill:red", '"style" is not drawn')):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, re.escape(want)):
                b.parse(text)

    def test_nothing_covers_anything(self):
        """In diagrams made at random no box or word covers another, no arrow runs through a box or a foreign word, and no two share a way."""
        flat = lambda a, c: (min(a[0], c[0]) - 0.5, min(a[1], c[1]) - 0.5, abs(a[0] - c[0]) + 1, abs(a[1] - c[1]) + 1)  # noqa: E731
        for seed in range(24):
            r = random.Random(seed)
            ids, out = [f"b{i}" for i in range(r.randint(2, 11))], [f"o{i}" for i in range(r.randint(0, 4))]
            pairs = [(ids[r.randrange(max(0, i - 4), i)], ids[i]) for i in range(1, len(ids))] + [r.sample(ids, 2) for _ in range(len(ids) // 4)] + [r.sample([o, r.choice(ids)], 2) for o in out]
            text = "\n".join(["flowchart LR", *(f'{i}["U{i[1:]}<br/>{"word " * r.randint(1, 6)}"]' for i in ids), *(f'{o}(["Outside"])' for o in out),
                              *(f'{x} {r.choice(["==>", "-->", "-.->", "<-->"])}{r.choice(["", "|some words|"])} {y}' for x, y in pairs)])
            spots = {f"U{i[1:]}": (x := r.random(), y := r.random(), {"left": 80 * x, "right": 80 - 80 * x, "top": 50 * y, "bottom": 50 - 50 * y}) for i in ids} if seed % 3 else {}
            plan = b.parse(text)
            d = b.layout(plan, spots)
            every, pieces = [*d["boxes"].values(), *d["labels"].values()], [(k, flat(a, c)) for k, w in enumerate(d["arrows"]) for a, c in zip(w, w[1:])]
            with self.subTest(seed=seed):
                self.assertEqual(d["real"], bool(spots))
                self.assertFalse([1 for n, p in enumerate(every) for q in every[n + 1:] if b.overlap(p, q) > 0.01])
                for k, piece in pieces:
                    self.assertEqual(min(piece[2:]), 1)                                                # straight, and never slanted
                    self.assertFalse([q for q in d["boxes"].values() if b.overlap(piece, (q[0] + 1, q[1] + 1, q[2] - 2, q[3] - 2))])
                    self.assertFalse([q for m, q in d["labels"].items() if m != k and b.overlap(piece, q)])
                    self.assertFalse([m for m, q in pieces if m != k and b.overlap(piece, q) > 1.01])      # crossing is one square unit
                x, y, w, h = d["rim"]
                for i, q in d["boxes"].items():
                    self.assertAlmostEqual(b.overlap(q, d["rim"]), 0 if plan["boxes"][i]["outside"] else q[2] * q[3])

    def test_it_is_arranged_like_the_board(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "lamp.kicad_pcb"
            file.write_text(BOARD)
            parts, size = b.board(file)
            self.assertEqual(size, (80, 50))
            self.assertEqual([round(v, 3) for v in parts["J1"][:2]], [0.05, 0.4])
            self.assertEqual({k: round(v) for k, v in parts["J1"][2].items()}, {"left": 0, "right": 72, "top": 16, "bottom": 26})
            d = b.layout(b.parse(LAMP), parts)
            self.assertTrue(d["real"])
            at = {i: (x + w / 2, y + h / 2) for i, (x, y, w, h) in d["boxes"].items()}
            self.assertLess(at["plug"][0], at["J1"][0])                                              # outside, at the edge with its plug
            self.assertLess(at["J1"][0], at["U1"][0])
            self.assertLess(at["U1"][1], at["U2"][1])                                                # above it, though it comes before it in the text
            self.assertIn("seen from the front", b.figure(LAMP, file))
            self.assertNotIn("seen from the front", b.figure(LAMP))
            file.write_text("(kicad_pcb)")                                                           # no outline: as without a board
            self.assertEqual(b.board(file), ({}, None))
            self.assertEqual(b.figure(LAMP, file), b.figure(LAMP))

    def test_finding_the_cells_ends(self):
        """In this diagram two boxes once changed places for ever, because the cost between them was counted twice."""
        at = {"b0": (0, .5), "b2": (0, .25), "b1": (0, .75), "b6": (.4, .25), "b3": (0, .75), "b4": (.6, .125), "b5": (.6, .375), "b7": (1, .75), "b8": (1, .5)}
        out = {"o0": ("left", .2, .25), "o1": ("left", .2, .75), "o2": ("left", .4, .75), "o3": ("right", .8, .75)}
        near = {"b0": ["b1", "b2"], "b1": ["b0", "b3", "o1"], "b2": ["b0", "b6", "o0"], "b3": ["b1", "b4", "b5", "o2"], "b4": ["b3", "b7", "b8"], "b5": ["b3"], "b6": ["b2"],
                "b7": ["b4", "b8", "o3"], "b8": ["b7", "b4"], "o0": ["b2"], "o1": ["b1"], "o2": ["b3"], "o3": ["b7"]}
        code = f"from tools import block_diagram as b; print(len(set(b.cells({at}, {out}, {near}, 5, 2)[0].values())))"
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), "13", done.stderr)

    def test_a_turned_part(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "x.kicad_pcb"
            file.write_text(BOARD.replace("(start -4 -4) (end 4 4)", "(start -1 -2) (end 9 2)"))          # 10 long to the right; turned by 90 degrees it points up
            self.assertEqual({k: round(v) for k, v in b.board(file)[0]["J1"][2].items()}, {"left": 2, "right": 74, "top": 11, "bottom": 29})

    def test_landscape(self):
        wide = "\n".join(f'a{n}["a box with a long name"] --> a{n + 1}["a box with a long name"]' for n in range(12))
        for first in ("flowchart LR", "flowchart TB"):
            d = b.layout(b.parse(f"{first}\n{wide}"))
            self.assertGreater(d["rim"][2], d["rim"][3])
            self.assertLess(d["rim"][2] * b.SMALLEST, b.PAGE)

    def test_drawing(self):
        plan = b.parse(LAMP)
        svg = ET.fromstring(b.svg(plan, b.layout(plan)))
        self.assertIn("12 V adapter to J1 (power); J1 to U1 (power)", svg.get("aria-label"))
        self.assertIn("Sensor to U2 (0 to 3 V, signal); U2 to U1 (speed, control or data); U2 to and from PC (signal)", svg.get("aria-label"))
        self.assertEqual(len(svg.findall("path")), 6)
        self.assertEqual(len(svg.findall("polygon")), 7)                                             # one goes both ways
        self.assertEqual([len(svg.findall(f"rect[@class='{c}']")) for c in ("box", "outside", "rim")], [3, 3, 1])
        self.assertEqual({"U1", "processor", "speed"} - {t.text for t in svg.findall("text")}, set())
        self.assertNotIn("control", b.figure("flowchart LR\na --> b"))                               # the key names only what is used
        self.assertIn("not on the board", b.figure(LAMP))

    def test_text_cannot_become_code(self):
        page = b.figure('flowchart LR\na["<script>alert(1)</script><br/>x & y"] -->|"<img src=x onerror=y>"| b["\' onload=z"]')
        self.assertNotIn("<script", page)
        self.assertNotIn("<img", page)
        ET.fromstring(page)

    def test_the_parts_of_a_text(self):
        for text, want in (("U1", {"U1"}), ("D1, D2 and F1", {"D1", "D2", "F1"}), ("R1 to R4", {"R1", "R2", "R3", "R4"}), ("R1–R3", {"R1", "R2", "R3"}), ("STM32 with USB2, 3V3, U1A", set()), ("LS1 and L1", {"LS1", "L1"})):
            with self.subTest(text=text):
                self.assertEqual(b.named(text, report_html.PARTS), want)
        self.assertEqual(b.begins("U1, 3.3 V for U2", report_html.PARTS), {"U1"})
        self.assertEqual(b.begins("converter L298", report_html.PARTS), set())

    def test_against_the_schematic(self):
        with tempfile.TemporaryDirectory() as temp:
            sheet = Path(temp) / "lamp.kicad_sch"
            sheet.write_text('(symbol (property "Reference" "U") (instances (path "/" (reference "U1"))))(property "Sheetfile" "sub.kicad_sch"')
            (Path(temp) / "sub.kicad_sch").write_text('(reference "J1") (reference "U2") (reference "#PWR01") (property "Sheetfile" "lamp.kicad_sch"')
            (Path(temp) / "old.kicad_sch").write_text('(reference "U9")')                              # does not belong to it
            self.assertEqual(b.references(sheet), {"U1", "U2", "J1"})
            body = f"```mermaid\n{LAMP}```\n"
            check = lambda text: b.faults(text, report_html.PARTS, sheet)  # noqa: E731
            self.assertEqual(check(body), [])
            self.assertEqual(check(body.replace('J1["J1<', 'J1["J1, F7<')), ["the block diagram shows F7, which is not in lamp.kicad_sch"])
            self.assertEqual(check(body.replace('U1["U1<', 'U1["U1, BZ1<')), ["the block diagram shows BZ1, which is not in lamp.kicad_sch"])
            self.assertEqual(check(body.replace("<b>U2</b><br/>", "")), ["neither the block diagram nor the text names U2 of lamp.kicad_sch"])
            self.assertEqual(check(body.replace("<b>U2</b><br/>", "") + "The processor U2 waits."), [])
            self.assertIn("has no partner", check(body.replace("PC\"])\n```", "PC\"])\n"))[0])
            self.assertEqual(check("Only words."), [])                                                   # older reports
            self.assertIn("cannot be drawn: line 3", check(body.replace("    %% a remark", "    what?"))[0])


class ReportTests(unittest.TestCase):
    def page(self, how):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()) as out:
            folder = Path(temp) / "lamp"
            folder.mkdir()
            (folder / "CURRENT.md").write_text("x")
            text = report.template("lamp").replace("(what this is, where it stands and what comes next, in two or three sentences)", "A lamp.").replace(report.UNWRITTEN, how)
            (folder / "REPORT.md").write_text(text, encoding="utf-8")
            code = report.main(["update", str(folder), "--without-kicad"])
            return code, out.getvalue(), (folder / "REPORT.html").read_text(encoding="utf-8")

    def test_in_the_report(self):
        code, out, page = self.page(f"Before.\n\n```mermaid\n{LAMP}```\n\nAfter.")
        self.assertEqual((code, "no block diagram" in out), (0, False))
        self.assertLess(page.index("<p>Before.</p>"), page.index('aria-label="Block diagram.'))
        self.assertLess(page.index('aria-label="Block diagram.'), page.index("<p>After.</p>"))
        self.assertNotIn("```", page)
        self.assertEqual(page.count("<script"), 1)

    def test_what_cannot_be_drawn_is_shown_and_reported(self):
        code, out, page = self.page("```mermaid\nflowchart LR\na --> <b\n```")
        self.assertEqual(code, 1)
        self.assertIn("How it works: the block diagram cannot be drawn: line 2", out)
        self.assertIn("cannot be drawn", page)
        self.assertIn("a --&gt; &lt;b", page)

    def test_other_text_between_marks_keeps_its_lines(self):
        self.assertIn('<pre class="wide">J1 -&gt; U1\n\n      |</pre>', self.page("```text\nJ1 -> U1\n\n      |\n```")[2])

    def test_a_missing_diagram_is_said_but_is_no_fault(self):
        code, out, _ = self.page("It shines.")
        self.assertEqual((code, "has no block diagram yet" in out), (0, True))

    def test_the_example_in_the_rules_can_be_drawn(self):
        text = re.sub(r"(?m)^  ", "", (ROOT / "AGENTS.md").read_text(encoding="utf-8").split("\n- **How it works:**")[1].split("\n- **")[0])
        self.assertEqual(b.drawings(text), [])                                                      # the longer marks around it show it as text
        inner = b.FENCE.search(text)[3]
        self.assertEqual((len(b.drawings(inner)), b.faults(inner, report_html.PARTS)), (1, []))


if __name__ == "__main__":
    unittest.main()
