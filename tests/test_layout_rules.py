"""The layout rules of docs/engineering-standards.md on boards written here with one fault each. Needs KiCad."""
import os
from pathlib import Path
import re
import tempfile
import unittest

from tests.test_pairs import two, write

ROOT = Path(__file__).resolve().parents[1]
GROUNDS = [(l, "GND", 0, 0, 100, 100) for l in ("In1.Cu", "In2.Cu")]


def part(ref, pads, at=(50, 50)):
    """pads: (number, x, y, width, height, net, more)."""
    return (f'(footprint "t:{ref}" (layer "F.Cu") (at {at[0]} {at[1]}) (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) (attr smd) '
            + " ".join(f'(pad "{n}" smd rect (at {x} {y}) (size {w} {h}) (layers "F.Cu" "F.Mask" "F.Paste") (net "{net}"){more})' for n, x, y, w, h, net, more in pads) + ")")


def pin(ref, net, x, y):
    return f'(footprint "t:{ref}" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) (attr through_hole) (pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1) (layers "*.Cu" "*.Mask") (net "{net}")))'


def chip(more=""):
    return part("U1", [(str(i), -2 + (i - 1) % 4, -2 if i < 5 else 2, .4, .8, "GND" if i == 1 else "+5V" if i == 8 else f"P{i}", ' (pintype "power_in")' if i in (1, 8) else "") for i in range(1, 9)] + [("9", 0, 0, 2.4, 2, "GND", more)])


class StandardsTests(unittest.TestCase):
    def test_the_rules_are_there_for_every_project(self):
        text = (ROOT / "docs/engineering-standards.md").read_text(encoding="utf-8").split("### Layout Rules")[1].split("\n### ")[0]
        self.assertEqual([int(n) for n in re.findall(r"^(\d+)\. \*\*", text, re.M)], list(range(1, 12)))
        for name in ("AGENTS.md", ".claude/skills/pcb-review/SKILL.md", ".claude/agents/ee-reviewer.md", ".codex/agents/ee-reviewer.toml"):
            self.assertIn('Layout Rules', (ROOT / name).read_text(encoding="utf-8"), name)


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real KiCad")
class RuleTests(unittest.TestCase):
    def found(self, lines=(), options={}, grounds=GROUNDS, **k):
        from tools.pcb.route_review import review
        with tempfile.TemporaryDirectory() as tmp:
            return review(write(tmp, list(lines) or [("A", "F.Cu", .2, [(40, 40), (60, 40)])], grounds=grounds, **k), **options)

    def test_edge(self):
        lines = [("SLOW", "F.Cu", .2, [(20, 1), (40, 1)]), ("CLK", "F.Cu", .2, [(20, 98), (30, 98)]), ("IN", "F.Cu", .2, [(20, 50), (40, 50)]), ("GND", "F.Cu", .2, [(50, 1), (60, 1)]), ("HOLE", "F.Cu", .2, [(65, 70), (75, 70)])]
        cutout = '(gr_rect (start 62 60) (end 78 69) (stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts"))'
        r = self.found(lines, dict(noisy="CLK"), extra=[cutout])["edge"]
        self.assertEqual([(w["net"], w["fast"], w["nearest_mm"], w["mm"]) for w in r], [("CLK", True, 1.9, 10.0), ("SLOW", False, .9, 20.0), ("HOLE", False, .9, 10.0)])
        usb = self.found(two(y=1.5))["edge"]
        self.assertEqual({w["net"]: w["fast"] for w in usb}, {"USB_D_P": True, "USB_D_N": True})

    def test_vias_in_pads(self):
        r = self.found(vias=[("P2", 49, 48), ("GND", 50, 50), ("P6", 49, 53)], extra=[chip()])
        self.assertEqual([(w["pad"], w["heat_pad"], w["filled"]) for w in r["via_in_pad"]], [("U1.2", False, False), ("U1.9", True, False)])
        filled = '(via (at 49 48) (size 0.45) (drill 0.2) (layers "F.Cu" "B.Cu") (capping yes) (filling yes) (net "P2"))'
        self.assertEqual([(w["pad"], w["filled"]) for w in self.found(extra=[chip(), filled])["via_in_pad"]], [("U1.2", True)])

    def test_heat_pads(self):
        vias = [("GND", 50 + x, 50) for x in (-.6, 0, .6, 1.8)] + [("GND", 60, 50)]
        for more in ("", ' (property pad_prop_heatsink)'):
            self.assertEqual([(w["pad"], w["mm2"], w["vias"]) for w in self.found(vias=vias, extra=[chip(more)])["heat_pads"]], [("U1.9", 4.8, 4)])
        self.assertEqual(self.found(extra=[chip()])["heat_pads"][0]["vias"], 0)

    def test_stitching(self):
        even = [("GND", x, y) for x in range(5, 100, 9) for y in range(5, 100, 9)]
        self.assertEqual(self.found(vias=even)["stitching"]["GND"]["far"], [])
        r = self.found(vias=[v for v in even if math_far(v, (50, 50), 12)])["stitching"]["GND"]
        self.assertTrue(r["far"] and all(abs(x - 50) < 12 and abs(y - 50) < 12 for _, (x, y) in r["far"]), r)
        self.assertAlmostEqual(r["farthest_mm"], r["far"][0][0], delta=.11)
        self.assertEqual(self.found(grounds=GROUNDS[:1])["stitching"], {})                                      # one layer: nothing to join
        self.assertEqual(self.found(extra=[pin("J9", "GND", 50, 50)], grounds=[(l, "GND", 46, 46, 54, 54) for l in ("In1.Cu", "In2.Cu")])["stitching"]["GND"]["far"], [])

    def test_test_points(self):
        lines = [("I2C_SDA", "F.Cu", .2, [(20, 20), (30, 20)]), ("SPI_SCK", "F.Cu", .2, [(20, 24), (30, 24)]), ("AMP", "F.Cu", .2, [(20, 28), (30, 28)])]
        r = self.found(lines, dict(quiet="AMP"), extra=[chip(), pin("J9", "SPI_SCK", 30, 24), part("TP1", [("1", 0, 0, 1, 1, "AMP", "")], (30, 28)), part("TP2", [("1", 0, 0, 1, 1, "GND", "")], (30, 32))])["test_points"]
        self.assertEqual(r, dict(supplies_without=["+5V"], data_without=["I2C_SDA"], wrong=["AMP"]))
        r = self.found(two(), extra=[part("TP1", [("1", 0, 0, 1, 1, "USB_D_P", "")], (25, 20))])["test_points"]
        self.assertEqual((r["wrong"], r["data_without"]), (["USB_D_P"], []))


def math_far(v, centre, r):
    return (v[1] - centre[0]) ** 2 + (v[2] - centre[1]) ** 2 > r * r


if __name__ == "__main__":
    unittest.main()
