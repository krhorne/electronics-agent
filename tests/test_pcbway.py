import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest

from tools.pcb.gerber_check import arc_points
from tools.pcb.pcbway import bom_rows, describe, edge_points, fitting, for_pcbway, package, pos_rows

BOARD = """(kicad_pcb
	(setup
		(stackup
			(layer "In1.Cu"
				(type "copper")
				(thickness 0.0175)
			)
			(layer "In2.Cu"
				(type "copper")
				(thickness 0.0175)
			)
""" + "".join(f"""			(layer "dielectric {n}"
				(type "{t}")
				(thickness {w})
				(material "FR4")
				(epsilon_r 4.5)
			)
""" for n, t, w in ((1, "prepreg", 0.21), (2, "core", 1.055), (3, "prepreg", 0.21))) + """		)
		(pad_to_mask_clearance 0)
		(pcbplotparams
		)
	)
	(gr_line
		(start 20 20)
		(end 120 84)
		(layer "Edge.Cuts")
	)
	(gr_line
		(start 0 0)
		(end 999 999)
		(layer "F.SilkS")
	)
	(gr_text "J3"
		(effects
			(font
				(size 0.8 0.8)
				(thickness 0.12)
			)
		)
	)
	(segment
		(width 0.12)
	)
)
"""


def row(refs, mpn, footprint, note="", value="10u", maker="KEMET"):
    return {"References": refs, "MPN": mpn, "Manufacturer": maker, "Footprint": f"Lib:{footprint}", "Note": note, "Value": value}


def part(ref, smd=True, dnp=False):
    return {"ref": ref, "footprint": "C_0805_2012Metric", "mid": [1.0, 2.0], "anchor": [1.0, 2.0], "pad1": [0.5, 2.0], "rotation": 90.0, "bottom": False, "smd": smd, "dnp": dnp}


EXTRA = {"describe": {}, "headers": {"PinHeader_1x02": ["Maker", "123", "Pin header"]}, "notes": {"123": "any brand"}}
CAP = ("C0805C104K5RACTU", "C_0805_2012Metric", "0805 X7R 50 V", "100n")


class BoardTests(unittest.TestCase):
    def test_only_the_limits_change(self):
        new = for_pcbway(BOARD, (20.0, 84.0))
        self.assertIn("(size 0.8 0.8)\n\t\t\t\t(thickness 0.15)", new)
        self.assertIn("(pad_to_mask_clearance 0.05)", new)
        self.assertIn("(aux_axis_origin 20 84)\n\t\t(pcbplotparams", new)
        self.assertEqual(new.count("(thickness 0.035)"), 2)
        self.assertEqual(new.count("(thickness 0.1855)"), 2)
        self.assertIn("(width 0.12)", new)     # tracks and lines stay
        self.assertEqual(len(new.splitlines()), len(BOARD.splitlines()) + 1)

    def test_a_board_that_has_an_origin_is_refused(self):
        with self.assertRaises(ValueError):
            for_pcbway(for_pcbway(BOARD, (20.0, 84.0)), (20.0, 84.0))

    def test_text_of_another_size_is_refused(self):
        with self.assertRaises(ValueError):
            for_pcbway(BOARD.replace("(size 0.8 0.8)", "(size 0.6 0.6)"), (0, 0))

    def test_edge_points_come_from_the_outline_only(self):
        self.assertEqual(edge_points(BOARD), [(20.0, 20.0), (120.0, 84.0)])


class PartsListTests(unittest.TestCase):
    def test_same_part_number_becomes_one_line(self):
        rows = [row("C10 C2", CAP[0], CAP[1], CAP[2], CAP[3]), row("C3", CAP[0], CAP[1], CAP[2], "100n 50V")]
        out = bom_rows(rows, {r: part(r) for r in ("C2", "C3", "C10")}, EXTRA)
        self.assertEqual(out, [[1, "C2,C3,C10", 3, "KEMET", CAP[0], "Ceramic capacitor 100 nF, 50 V, X7R, 10 %, 0805", "0805", "SMD", ""]])

    def test_generic_headers_get_their_real_number(self):
        out = bom_rows([row("J1", "any", "PinHeader_1x02")], {"J1": part("J1", smd=False)}, EXTRA)
        self.assertEqual(out[0][3:], ["Maker", "123", "Pin header", "PinHeader_1x02", "thru-hole", "any brand"])

    def test_a_part_missing_on_one_side_is_refused(self):
        rows = [row("C2", CAP[0], CAP[1], CAP[2], CAP[3])]
        for parts in ({}, {"C2": part("C2"), "C9": part("C9")}):
            with self.assertRaises((ValueError, KeyError)):
                bom_rows(rows, parts, EXTRA)

    def test_parts_that_stay_empty_are_not_bought(self):
        rows = [row("C2 C71", CAP[0], CAP[1], CAP[2], CAP[3]), row("C72", "NO-DESCRIPTION", "C_Disc")]
        parts = {"C2": part("C2"), "C71": part("C71", dnp=True), "C72": part("C72", smd=False, dnp=True)}
        out = bom_rows(rows, parts, EXTRA)
        self.assertEqual([line[1:3] for line in out], [["C2", 1]])
        with self.assertRaises(ValueError):          # an empty place that the parts list does not know
            bom_rows(rows[:1], parts, EXTRA)
        self.assertEqual(fitting(parts.values()), "1 are fitted. DO NOT FIT C71 and C72: leave their holes open.")
        self.assertEqual(fitting([part("C2")]), "All 1 are fitted.")

    def test_descriptions(self):
        text = lambda mpn, note, value: describe(row("R1", mpn, "R_0805_2012Metric", note, value), {})  # noqa: E731
        self.assertEqual(text("TNPW080524K9BEEA", "0.1 %, 25 ppm/K, E24/E192", "24.9k 0.1%"), "Thin film resistor 24.9 kohm, 0.1 %, 25 ppm/K")
        self.assertEqual(text("CRCW080522R0FKEA", "1 %, 100 ppm/K", "22R"), "Thick film resistor 22 ohm, 1 %, 100 ppm/K")
        with self.assertRaises(ValueError):
            describe(row("U1", "UNKNOWN", "SOIC-8"), {})

    def test_packages(self):
        self.assertEqual([package(f) for f in ("C_1210_3225Metric", "D_SMB", "TSSOP-20_4.4x6.5mm_P0.65mm")], ["1210", "SMB", "TSSOP-20_4.4x6.5mm"])


class PlacementTests(unittest.TestCase):
    def test_only_fitted_surface_mount_parts(self):
        out = pos_rows([part("C10"), part("C2"), part("J1", smd=False), part("C3", dnp=True)], {"C2": "a", "C10": "b"})
        self.assertEqual(out[0], ["C2", "0805", "1.000mm", "2.000mm", "1.000mm", "2.000mm", "0.500mm", "2.000mm", "T", "90.00", "a"])
        self.assertEqual([r[0] for r in out], ["C2", "C10"])


class ArcTests(unittest.TestCase):
    def test_quarter_and_full_turn(self):
        quarter = arc_points((1, 0), (0, 1), (0, 0), clockwise=False)
        self.assertTrue(all(abs(math.hypot(*p) - 1) < 1e-9 for p in quarter))
        self.assertLess(max(p[0] for p in arc_points((1, 0), (0, 1), (0, 0), clockwise=False)[1:]), 1)
        self.assertLess(min(p[1] for p in arc_points((1, 0), (0, 1), (0, 0), clockwise=True)), -.99)
        self.assertLess(min(p[0] for p in arc_points((1, 0), (1, 0), (0, 0), clockwise=True)), -.99)

    def test_a_wrong_centre_is_refused(self):
        with self.assertRaises(ValueError):
            arc_points((14, 55.6), (14.1, 55.6), (0, 0), clockwise=False)


GERBER = """%FSLAX46Y46*%
%MOMM*%
%ADD10C,0.2*%
G01*
G75*
D10*
{}
M02*
"""


@unittest.skipUnless(importlib.util.find_spec("gerbonara") and importlib.util.find_spec("shapely"), "needs gerbonara and shapely")
class DrawnTests(unittest.TestCase):
    """What the Gerber library says must mean what we take it for: shapes away from 0, 0 with an area known by hand."""

    def drawn(self, lines):
        from tools.pcb.gerber_check import drawn
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "a-F_Cu.gbr"
            file.write_text(GERBER.format(lines))
            return drawn(file)

    def same(self, got, area, bounds):
        self.assertAlmostEqual(got.area, area, delta=.003 * area)
        for a, b in zip(got.bounds, bounds):
            self.assertAlmostEqual(a, b, delta=.003)

    def test_filled_outline_with_straight_sides(self):
        self.same(self.drawn("G36*\nX10000000Y20000000D02*\nX14000000Y20000000D01*\nX14000000Y23000000D01*\nX10000000Y23000000D01*\nX10000000Y20000000D01*\nG37*"), 12, (10, 20, 14, 23))

    def test_filled_outline_with_straight_and_round_sides(self):        # 4 x 2 mm with a half circle of 1 mm at the right end, once outwards and once inwards
        for way, sign, right in (("G03", 1, 15), ("G02", -1, 14)):
            got = self.drawn(f"G36*\nX10000000Y20000000D02*\nX14000000Y20000000D01*\n{way}*\nX14000000Y22000000I0J1000000D01*\nG01*\nX10000000Y22000000D01*\nX10000000Y20000000D01*\nG37*")
            self.same(got, 8 + sign * math.pi / 2, (10, 20, right, 22))

    def test_drawn_arc_and_full_circle(self):
        self.same(self.drawn("X12000000Y20000000D02*\nG03*\nX10000000Y22000000I-2000000J0D01*"), math.pi * .2 + math.pi * .01, (9.9, 19.9, 12.1, 22.1))       # a quarter of a ring and two half round ends
        self.same(self.drawn("X12000000Y20000000D02*\nG03*\nX12000000Y20000000I-2000000J0D01*"), 4 * math.pi * .2, (7.9, 17.9, 12.1, 22.1))


    def test_round_holes_and_slots(self):
        from tools.pcb.gerber_check import drilled
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "a-PTH.drl"
            file.write_text("M48\nFMAT,2\nMETRIC\nT1C0.300\nT2C1.000\n%\nG90\nG05\nT1\nX10.0Y20.0\nT2\nX12.0Y25.0G85X12.0Y23.0\nT0\nM30\n")
            self.assertEqual(drilled(file), [(10, 20, 10, 20, .3), (12, 23, 12, 25, 1)])


class HoleTests(unittest.TestCase):
    def test_every_hole_needs_its_partner(self):
        from tools.pcb.gerber_check import hole, same_holes
        slot, a, b = hole((12, 25), (12, 23), 1), hole((1.4999, 5), (1.4999, 5), .3), hole((1.5, 2), (1.5, 2), .3)
        self.assertEqual(slot, hole((12, 23), (12, 25), 1))
        self.assertTrue(same_holes([a, b, slot], [hole((1.501, 2), (1.501, 2), .3), slot, a]))
        for other in ([a, b], [a, b, slot, b], [a, b, hole((12, 23), (12, 24.9), 1)], [a, b, hole((12, 23), (12, 25), 1.1)], [a, a, slot], [a, b, hole((12, 23), (12, 23), 1)]):
            self.assertFalse(same_holes([a, b, slot], other))
            self.assertFalse(same_holes(other, [a, b, slot]))


if __name__ == "__main__":
    unittest.main()
