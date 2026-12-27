"""Hole-to-hole check for PCBWay and the one-via-open check. KiCad is not needed here."""
import unittest

from tools.pcb.pcbway import between, drill_holes, hole_gaps

try:
    import shapely
except ImportError:
    shapely = None

HEAD = """M48
; DRILL file KiCad 10.0.9
; FORMAT={-:-/ absolute / metric / decimal}
FMAT,2
METRIC
; #@! TA.AperFunction,Plated,PTH,ViaDrill
T1C0.300
T2C1.000
%
G90
G05
"""


class DrillFileTests(unittest.TestCase):
    def test_round_holes_and_slots(self):
        text = HEAD + "T1\nX2.9Y40.5\nX-3.7Y-41.6\nT2\nX1.0Y2.0G85X3.0Y2.0\nM30\n"
        self.assertEqual(drill_holes(text), [(2.9, 40.5, 2.9, 40.5, .3), (-3.7, -41.6, -3.7, -41.6, .3), (1, 2, 3, 2, 1)])

    def test_unknown_lines_and_inches_are_refused(self):
        for text in (HEAD + "T1\nX1.0\n", HEAD + "X1.0Y1.0\n", HEAD + "T1\nM15\n", HEAD.replace("METRIC", "INCH") + "T1\nX1.0Y1.0\n"):
            with self.assertRaises(ValueError):
                drill_holes(text)


class HoleGapTests(unittest.TestCase):
    hole = staticmethod(lambda x, y, d=.3: (x, y, x, y, d))

    def test_the_gap_is_edge_to_edge(self):
        least, close = hole_gaps([self.hole(0, 0), self.hole(.565, 0), self.hole(5, 5)])
        self.assertAlmostEqual(least, .265)
        self.assertEqual([c[0] for c in close], [.265])

    def test_exactly_at_the_limit_passes(self):
        self.assertEqual(hole_gaps([self.hole(0, 0), self.hole(.58, 0)])[1], [])

    def test_a_small_hole_beside_a_large_one(self):
        # sorted by position, other holes stand between the two
        holes = [self.hole(0, 0, 3.2), self.hole(.5, 9), self.hole(1, 9), self.hole(1.9, 0)]
        self.assertEqual([c[0] for c in hole_gaps(holes)[1]], [.15, .2])

    def test_slots(self):
        slot = (0, 0, 4, 0, 1)
        self.assertAlmostEqual(between(slot, self.hole(2, 1)), 1)
        self.assertAlmostEqual(between(slot, (2, -1, 2, 1, 1)), 0)
        self.assertEqual([c[0] for c in hole_gaps([slot, self.hole(2, .8)])[1]], [.15])


def box(x1, y1, x2, y2):
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


def sample(second_via=False, fill=False):
    """C1.1 --top-- via --bottom-- via --top-- U1.1 and U1.2; optionally a second via beside the right one, or a fill under everything."""
    top, bottom = ["F.Cu"], ["B.Cu"]
    b = {"pads": [{"pad": p, "net": "3V3", "layers": top, "poly": box(x, 0, x + 1, 1)} for p, x in (("C1.1", 0), ("U1.1", 10), ("U1.2", 12))],
         "tracks": [{"net": "3V3", "layers": layer, "poly": box(x1, .4, x2, .6)} for layer, x1, x2 in ((top, .5, 3), (bottom, 3, 8), (top, 7, 12.5))],
         "vias": [{"net": "3V3", "at": [x, .5], "layers": top + bottom, "size": .6} for x in ([3, 8] + [7.2] * second_via)], "fills": []}
    if fill:
        b["fills"].append({"net": "3V3", "layers": top, "poly": box(-1, -1, 14, 2), "holes": []})
    return b


@unittest.skipUnless(shapely, "shapely is not installed")
class SingleViaTests(unittest.TestCase):
    def check(self, *args, **kw):
        from tools.pcb.single_vias import single_vias
        return single_vias(*args, **kw)

    def test_the_smaller_side_is_listed(self):
        self.assertEqual(self.check(sample()), {("3V3", 3, .5): ["C1.1"], ("3V3", 8, .5): ["C1.1"]})

    def test_a_second_via_removes_the_finding(self):
        self.assertEqual(self.check(sample(second_via=True)), {("3V3", 3, .5): ["C1.1"]})

    def test_a_filled_zone_counts_as_copper(self):
        self.assertEqual(self.check(sample(fill=True)), {})

    def test_choice_of_nets_and_pads(self):
        self.assertEqual(len(self.check(sample(), nets="3V3|5V", pads=["C1.1"])), 2)
        self.assertEqual(self.check(sample(), pads=["U1.2"]), {})
        for kw in ({"nets": "V3"}, {"pads": ["U9.1"]}):
            with self.assertRaises(ValueError):
                self.check(sample(), **kw)

    def test_the_sheet_path_in_front_of_a_net_name_is_no_obstacle(self):
        board = sample()
        for part in board.values():
            for item in part:
                item["net"] = "/Supply/" + item["net"]
        self.assertEqual(len(self.check(board, nets="3V3")), 2)
        self.assertEqual(len(self.check(board, nets="/Supply/.*")), 2)

    def test_copper_on_another_layer_does_not_connect(self):
        broken = sample()
        broken["tracks"][1]["layers"] = ["In1.Cu"]
        with self.assertRaisesRegex(ValueError, "not in one piece"):
            self.check(broken)


if __name__ == "__main__":
    unittest.main()
