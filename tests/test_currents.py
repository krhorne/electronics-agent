"""Current in traces, vias and copper areas, against values worked out by hand. The last test needs KiCad."""
import copy
import math
import os
import tempfile
import unittest

try:
    import numpy as np
except ImportError:
    np = None
from tests.small_board import make
from tools.pcb import currents
from tools.pcb.currents import RHO, area_for, barrel, rise

LAYERS = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
SHEET = RHO / 35e-6                                                     # ohm for each square of 35 um copper


def square(x, y, half=.4):
    return [[x - half, y - half], [x + half, y - half], [x + half, y + half], [x - half, y + half]]


def pad(name, x, y, half=.4, layers=("F.Cu",)):
    return dict(pad=name, net="N", shapes={l: [square(x, y, half)] for l in layers})


def track(a, b, width, layer="F.Cu"):
    return dict(net="N", layer=layer, a=list(a), b=list(b), width=width)


def via(x, y, drill=.3, size=.6):
    return dict(net="N", at=[x, y], layers=LAYERS, size=size, drill=drill)


def board(pads, tracks=(), vias=(), fills=()):
    return dict(layers=LAYERS, nets={"N": ["N"]}, pads=list(pads), tracks=list(tracks), vias=list(vias), fills=[dict(net="N", layer=l, rings=r) for l, r in fills], copper={}, depth=1.6)


def run(b, amps, **more):
    return currents.check(b, dict(nets={"N": dict(amps=amps, **more.pop("net", {}))}, **more))


class RuleTests(unittest.TestCase):
    def test_ipc_2221(self):
        # the usual table for 1 oz copper outside and 10 C: 1 A about 0.30 mm, 2 A about 0.78 mm, 3 A about 1.37 mm; inside 1 A about 0.78 mm
        for amps, width, inside in ((1, .30, False), (2, .78, False), (3, 1.37, False), (1, .78, True)):
            self.assertAlmostEqual(area_for(amps, 10, inside) / .035, width, delta=.02)
        self.assertAlmostEqual(rise(2, area_for(2, 17, True), True), 17, places=6)


@unittest.skipIf(np is None, "numpy is missing")
class NetworkTests(unittest.TestCase):
    def test_a_straight_trace(self):
        r = run(board([pad("A.1", 0, 0), pad("B.1", 20.8, 0)], [track((0, 0), (20.8, 0), .5)]), {"A.1": 1, "B.1": -1})["nets"]["N"]
        self.assertAlmostEqual(r["drop_mV"]["B.1"], SHEET * 20 / .5 * 1e3, delta=.02 * SHEET * 20 / .5 * 1e3)       # 20 mm between the pads
        self.assertAlmostEqual(r["traces"][0]["amps"], 1, places=3)

    def test_two_ways_share_and_a_side_branch_carries_nothing(self):
        b = board([pad("A.1", 0, 0), pad("B.1", 20, 0), pad("C.1", 10, 9)], [track((0, 0), (20, 0), .5), track((0, 0), (0, 5), .25), track((0, 5), (20, 5), .25), track((20, 5), (20, 0), .25), track((10, 0), (10, -9), .1)])
        r = run(b, {"A.1": 3, "B.1": -3})["nets"]["N"]
        near = lambda y: max(q["amps"] for q in r["traces"] if q["a"][1] == q["b"][1] == y)  # noqa: E731
        ways = 19.2 / .5, (20 + 2 * 4.6) / .25
        self.assertAlmostEqual(near(0), 3 * ways[1] / sum(ways), delta=.03)
        self.assertAlmostEqual(near(5), 3 * ways[0] / sum(ways), delta=.03)
        self.assertEqual(max(q["amps"] for q in r["traces"] if q["width_mm"] == .1), 0)

    def test_a_trace_that_ends_on_the_middle_of_another(self):
        b = board([pad("A.1", 0, 0), pad("B.1", 20, 0), pad("C.1", 10, 10)], [track((0, 0), (20, 0), .5), track((10, .1), (10, 10), .3)])
        r = run(b, {"A.1": 2, "B.1": -1, "C.1": -1})["nets"]["N"]
        self.assertEqual({round(q["amps"], 2) for q in r["traces"] if q["width_mm"] == .5}, {1.0, 2.0, 0.0} & {round(q["amps"], 2) for q in r["traces"] if q["width_mm"] == .5})
        self.assertAlmostEqual(max(q["amps"] for q in r["traces"] if q["width_mm"] == .3), 1, places=3)

    def test_two_traces_that_cross_in_the_middle(self):
        # no end at the crossing; found on a real board, where the tool saw no way to two pins
        across, down = track((0, 0), (20, 0), .5), track((10, -10), (10, 10), .25)
        pads = [pad("A.1", 0, 0), pad("B.1", 20, 0), pad("C.1", 10, 10)]
        for tracks in ([across, down], [down, across]):
            r = run(board(pads, tracks), {"A.1": 3, "B.1": -1, "C.1": -2})["nets"]["N"]
            self.assertAlmostEqual(r["drop_mV"]["C.1"] / ((3 * 9.6 / .5 + 2 * 9.6 / .25) * SHEET * 1e3), 1, delta=.02)
            self.assertAlmostEqual(r["drop_mV"]["B.1"] / ((3 * 9.6 / .5 + 1 * 9.6 / .5) * SHEET * 1e3), 1, delta=.02)

    def test_vias_share(self):
        for n in (1, 2, 4):
            xs = [10 + i for i in range(n)]
            b = board([pad("A.1", 0, 0), pad("B.1", 30, 0, layers=("B.Cu",))], [track((0, 0), (10 + n - 1, 0), 4), track((10, 0), (30, 0), 4, "B.Cu")], [via(x, 0) for x in xs])
            r = run(b, {"A.1": 2, "B.1": -2})["nets"]["N"]
            self.assertAlmostEqual(sum({tuple(q["at"]): q["amps"] for q in r["vias"]}.values()), 2, places=2)
            self.assertLess(max(q["amps"] for q in r["vias"]), 2 / n * 1.35)

    def test_an_area_is_a_strip_of_its_width(self):
        ring = [[0, 0], [40, 0], [40, 5], [0, 5]]
        b = board([pad("A.1", 0, 2.5, 2.5), pad("B.1", 40, 2.5, 2.5)], fills=[("F.Cu", [ring])])
        r = run(b, {"A.1": 5, "B.1": -5})["nets"]["N"]
        self.assertAlmostEqual(r["drop_mV"]["B.1"] / (5 * SHEET * 35 / 5 * 1e3), 1, delta=.02)
        a = r["areas"]["F.Cu"]
        self.assertAlmostEqual(a["width_mm"], 5, delta=.4)
        self.assertAlmostEqual(a["rise_C"], rise(5, 5 * .035, False), delta=.15 * rise(5, 5 * .035, False))

    def test_a_narrow_place_in_an_area_is_found_there(self):
        for width in (.5, 1.0, 2.0):
            m = 10 + width / 2, 10 - width / 2
            ring = [[0, 0], [20, 0], [20, m[1]], [24, m[1]], [24, 0], [44, 0], [44, 20], [24, 20], [24, m[0]], [20, m[0]], [20, 20], [0, 20]]
            r = run(board([pad("A.1", 2, 10, 1), pad("B.1", 42, 10, 1)], fills=[("In1.Cu", [ring])] + [("F.Cu", [square(2, 10, 1)]), ("F.Cu", [square(42, 10, 1)])], vias=[via(2, 10), via(42, 10)]), {"A.1": 2, "B.1": -2})
            a = r["nets"]["N"]["areas"]["In1.Cu"]
            self.assertTrue(19.5 <= a["at"][0] <= 24.5 and abs(a["at"][1] - 10) <= width / 2 + .2, a)
            self.assertAlmostEqual(a["width_mm"], width, delta=.21)
            self.assertAlmostEqual(a["rise_C"] / rise(2, width * .035, True), 1, delta=.3)
            self.assertEqual(any("narrow place" in p for p in r["problems"]), rise(2, width * .035, True) > 10)

    def test_a_gap_in_an_area_is_not_jumped(self):
        half = lambda x: [[x, 0], [x + 10, 0], [x + 10, 10], [x, 10]]  # noqa: E731
        for gap in (.25, .3, .33):
            b = board([pad("A.1", 1, 5, .5), pad("B.1", 19, 5, .5)], fills=[("F.Cu", [half(0)]), ("F.Cu", [half(10 + gap)])])
            with self.assertRaisesRegex(ValueError, "no copper between"):
                run(b, {"A.1": 1, "B.1": -1})

    def test_a_thin_trace_is_named_with_its_place(self):
        b = board([pad("A.1", 0, 0), pad("B.1", 30, 0)], [track((0, 0), (12, 0), 1.5), track((12, 0), (15, 0), .2), track((15, 0), (30, 0), 1.5)])
        r = run(b, {"A.1": 1.9, "B.1": -1.9}, net={"max_drop_mV": 5})
        self.assertEqual(len(r["problems"]), 2, r["problems"])
        self.assertIn("(12, 0) to (15, 0)", " ".join(r["problems"]))
        self.assertIn("5 allowed", " ".join(r["problems"]))
        self.assertEqual(run(b, {"A.1": .1, "B.1": -.1})["problems"], [])

    def test_wrong_input_is_refused(self):
        b = board([pad("A.1", 0, 0), pad("B.1", 30, 0)], [track((0, 0), (30, 0), 1)])
        for amps in ({"A.1": 1, "B.1": -.5}, {"A.1": 1, "X.1": -1}):
            with self.assertRaises(ValueError):
                run(b, amps)
        with self.assertRaises(ValueError):
            currents.check({**b, "nets": {"N": []}}, dict(nets={"N": dict(amps=1)}))

    def test_without_pins_everything_carries_all(self):
        r = run(board([pad("A.1", 0, 0), pad("B.1", 30, 0)], [track((0, 0), (30, 0), 1), track((5, 0), (5, 4), .2)], [via(9, 0)]), 1.9)
        self.assertEqual({q["amps"] for q in r["nets"]["N"]["traces"] + r["nets"]["N"]["vias"]}, {1.9})


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1" and np, "real KiCad")
class RealBoardTests(unittest.TestCase):
    """The supply trace of the small test board: 22 mm of 1 mm trace and two vias on the way from the plug to C3."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.pcb = make(cls.temp.name)

    def test_the_voltage_lost_in_the_supply_trace(self):
        before = self.pcb.read_bytes()
        r = currents.run(self.pcb, dict(nets={"VCC": dict(amps={"J1.1": 1, "C3.1": -1})}))
        by_hand = SHEET * 22 / 1.0 + 2 * RHO * 1.6e-3 / (math.pi * .3e-3 * 18e-6)              # squares of trace, and the walls of two vias, 18 um thick
        self.assertAlmostEqual(r["nets"]["VCC"]["drop_mV"]["C3.1"], by_hand * 1e3, delta=1)
        self.assertEqual(sum("via at" in p for p in r["problems"]), 2)                         # 1 A through one 0.3 mm via, twice
        self.assertEqual(self.pcb.read_bytes(), before)

    def test_a_planted_thin_trace(self):
        import json
        from tools.pcb.jlcpcb import in_kicad
        b = {**in_kicad(currents.DUMP, self.pcb, json.dumps(["VCC"])), "copper": {}}
        spec = dict(nets={"VCC": dict(amps={"J1.1": 1, "C3.1": -1})})
        good, bad = currents.check(b, spec), copy.deepcopy(b)
        long_ = max(bad["tracks"], key=lambda t: math.dist(t["a"], t["b"]))
        long_["width"] = .15
        self.assertTrue([p for p in currents.check(bad, spec)["problems"] if "0.15 mm" in p])
        self.assertFalse([p for p in good["problems"] if "0.15 mm" in p])


if __name__ == "__main__":
    unittest.main()
