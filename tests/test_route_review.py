"""The route review on the small test board, which has two weak vias on purpose. Needs KiCad."""
import os
from pathlib import Path
import tempfile
import unittest

from tests.small_board import DOWN, ORIGIN, UP, make
from tools.pcb.route_review import review, stackup

STACKUP = """(kicad_pcb
\t(setup
\t\t(stackup
\t\t\t(layer "F.Cu"
\t\t\t\t(type "copper")
\t\t\t\t(thickness 0.035)
\t\t\t)
\t\t\t(layer "dielectric 1"
\t\t\t\t(type "prepreg")
\t\t\t\t(thickness 0.21)
\t\t\t\t(epsilon_r 4.4)
\t\t\t)
\t\t\t(layer "In1.Cu"
\t\t\t\t(type "copper")
\t\t\t\t(thickness 0.0175)
\t\t\t)
\t\t\t(layer "dielectric 2"
\t\t\t\t(type "core")
\t\t\t\t(thickness 1.055)
\t\t\t)
\t\t\t(layer "B.Cu"
\t\t\t\t(type "copper")
\t\t\t\t(thickness 0.035)
\t\t\t)
\t\t)
\t)
)
"""


class StackupTests(unittest.TestCase):
    def test_copper_thickness_is_read_from_the_board_file(self):
        with tempfile.TemporaryDirectory() as t:
            board = Path(t) / "b.kicad_pcb"
            board.write_text(STACKUP, encoding="utf-8")
            copper, between = stackup(board)
        self.assertEqual(copper, {"F.Cu": 35, "In1.Cu": 17.5, "B.Cu": 35})
        self.assertEqual(between, {"F.Cu": .21, "In1.Cu": 1.055})


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real KiCad")
class RouteReviewTests(unittest.TestCase):
    def test_the_small_board(self):
        with tempfile.TemporaryDirectory() as t:
            board = make(t)
            before = board.read_bytes()
            r = review(board)
            self.assertEqual(board.read_bytes(), before)
        self.assertEqual({(q["net"], *q["at"]) for q in r["single_vias"]}, {("VCC", ORIGIN[0] + x, ORIGIN[1] + y) for x, y in (DOWN, UP)})
        for q in r["single_vias"]:                                              # one pad on either side of it: both are right
            self.assertIn(q["cut_off"], (["J1.1"], ["C3.1"]))
        self.assertEqual({q["kind"] for q in r["single_vias"]}, {"supply"})
        self.assertEqual({n.rsplit("/", 1)[-1] for n in r["open"]}, {"VCC", "OUT", "LED_A", "DIS", "THR", "CV"})      # everything the routers still have to do
        self.assertFalse(r["stackup_in_file"])


if __name__ == "__main__":
    unittest.main()
