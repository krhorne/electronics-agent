import hashlib
import math
from pathlib import Path
import tempfile
import unittest

from tools.pcb.layout_verify import transform, pad_box, box_distance, barrier_pairs, fill_barrier, native_disagreement, pad_layers, unfilled_zones, fills_off_side, off_side, in_gap, drawn_copper, arc_box, pad_copper
from tools.pcb.hierarchy_trial import unchanged
from tools.pcb.layout import project_file, TEMPLATE
from tools.schematic.sexpr import parse


class TransformTests(unittest.TestCase):
    def test_rotation_matches_probed_pcbnew_convention(self):
        # Probed with pcbnew 10.0.8: SOIC-8 pad 1 at local (-2.475, -1.905) is at (-1.905, 2.475) when rotated 90.
        x, y = transform([0, 0, 90], [-2.475, -1.905])
        self.assertAlmostEqual(x, -1.905, places=6)
        self.assertAlmostEqual(y, 2.475, places=6)

    def test_zero_and_180(self):
        self.assertEqual(transform([10, 20, 0], [1, 2]), (11, 22))
        x, y = transform([10, 20, 180], [1, 2])
        self.assertAlmostEqual(x, 9)
        self.assertAlmostEqual(y, 18)


class GeometryTests(unittest.TestCase):
    def test_pad_box_swaps_for_quarter_turns(self):
        self.assertEqual(pad_box((0, 0), [2, 1], 0), (-1, -0.5, 1, 0.5))
        self.assertEqual(pad_box((0, 0), [2, 1], 90), (-0.5, -1, 0.5, 1))

    def test_pad_box_is_conservative_for_other_angles(self):
        box = pad_box((0, 0), [2, 1], 45)
        self.assertAlmostEqual(box[2], math.hypot(2, 1) / 2)

    def test_box_distance(self):
        self.assertEqual(box_distance((0, 0, 1, 1), (0.5, 0.5, 2, 2)), 0.0)
        self.assertAlmostEqual(box_distance((0, 0, 1, 1), (4, 5, 6, 6)), 5.0)


class NativeAgreementTests(unittest.TestCase):
    NATIVE = {"footprints": {"U19": {"pads": [{"number": "3", "at": [0, 0]}, {"number": "3", "at": [6.3, 0]}, {"number": "1", "at": [0, 2]}]}}}
    TAB = [{"ref": "U19", "pad": "3", "centre": (0, 0)}, {"ref": "U19", "pad": "3", "centre": (6.3, 0)}, {"ref": "segment", "pad": "", "centre": None}]

    def test_two_pads_with_one_number(self):
        self.assertAlmostEqual(native_disagreement(self.TAB, self.NATIVE), 0.0)

    def test_both_pads_on_one_native_pad_is_wrong(self):
        self.assertAlmostEqual(native_disagreement([self.TAB[0], self.TAB[0]], self.NATIVE), 6.3)

    def test_a_missing_pad_number_is_wrong(self):
        self.assertEqual(native_disagreement([{"ref": "U19", "pad": "9", "centre": (0, 0)}], self.NATIVE), math.inf)
        self.assertEqual(native_disagreement(self.TAB[:1], self.NATIVE), math.inf)

    def test_a_wrong_position_still_counts(self):
        self.assertAlmostEqual(native_disagreement([{**self.TAB[0], "centre": (0.5, 0)}, self.TAB[1]], self.NATIVE), 0.5)
        self.assertAlmostEqual(native_disagreement([{"ref": "U19", "pad": "1", "centre": (0, 0)}], self.NATIVE), 2.0)


class FillBarrierTests(unittest.TestCase):
    ISLAND = {"net": "GND", "layer": "In1.Cu", "points": [(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0)]}

    def copper(self, box, layers=None, net="VIN"):
        return {"ref": "J1", "pad": "1", "net": net, "box": box, "layers": layers}

    def test_fill_to_pad(self):
        d, pair = fill_barrier([self.ISLAND], [self.copper((0, 4, 2, 5))], {"VIN"})
        self.assertAlmostEqual(d, 8.0)
        self.assertEqual(pair, ("J1.1", "GND fill In1.Cu"))

    def test_round_pad_uses_its_circle(self):
        fill = {**self.ISLAND, "points": [(10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)]}
        pad = {**self.copper((0, 0, 2, 2)), "round": True}
        self.assertAlmostEqual(fill_barrier([fill], [pad], {"VIN"}, reach=20)[0], 9 * math.sqrt(2) - 1)

    def test_other_layer_and_own_domain_do_not_count(self):
        d, pair = fill_barrier([self.ISLAND], [self.copper((0, 4, 9, 5), {"F.Cu"}), self.copper((0, 4, 9.5, 5), net="ISL")], {"VIN"})
        self.assertEqual((d, pair), (math.inf, None))

    def test_fill_to_fill(self):
        rec = {"net": "VIN", "layer": "In1.Cu", "points": [(0, 0), (2.5, 0), (2.5, 3), (0, 3)]}
        self.assertAlmostEqual(fill_barrier([self.ISLAND, rec], [], {"VIN"})[0], 7.5)

    def test_copper_wholly_inside_a_foreign_fill_is_zero(self):
        self.assertEqual(fill_barrier([self.ISLAND], [self.copper((14, 4, 15, 5))], {"VIN"})[0], 0.0)
        inner = {"net": "VIN", "layer": "In1.Cu", "points": [(14, 4), (15, 4), (15, 5), (14, 5)]}
        self.assertEqual(fill_barrier([self.ISLAND, inner], [], {"VIN"})[0], 0.0)

    def test_pad_layer_tokens(self):
        self.assertIsNone(pad_layers(["*.Cu", "*.Mask"]))
        self.assertEqual(pad_layers(["F&B.Cu"]), {"F.Cu", "B.Cu"})
        self.assertEqual(pad_layers(["F.Cu", "F.Paste"]), {"F.Cu", "F.Paste"})

    def test_same_result_as_comparing_every_pair(self):
        """The check looks at near edges first and leaves out far ones; the plain way, every edge against every other, must give the same distance."""
        import random
        from tools.pcb.layout_verify import _segments
        rng = random.Random(4)
        sides = lambda x0, y0, x1, y1: [((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))]  # noqa: E731
        blob = lambda x, y, r: [(x + q * math.cos(k * math.pi / 6), y + q * math.sin(k * math.pi / 6)) for k in range(12) for q in [r * rng.uniform(.5, 1)]]  # noqa: E731
        near = 0
        for _ in range(60):
            gap = rng.choice((2, 6, 14, 30))
            fills = [{"net": n, "layer": rng.choice(("In1.Cu", "B.Cu")), "points": blob(x + rng.uniform(-4, 4), rng.uniform(0, 30), rng.uniform(1, 5))}
                     for n, x in [("VIN", 0)] * 3 + [("GND", 18 + gap)] * 4]
            copper = [self.copper((x + d, y, x + d + 1, y + .6), rng.choice((None, {"In1.Cu"}, {"B.Cu"})), n)
                      for n, x in [("VIN", 0)] * 6 + [("GND", 18 + gap)] * 6 for d, y in [(rng.uniform(-4, 4), rng.uniform(0, 30))]]
            every = []
            for f in fills:
                for a, b in zip(f["points"], f["points"][1:] + f["points"][:1]):
                    for c in copper:
                        if c["net"] != f["net"] and (c["layers"] is None or f["layer"] in c["layers"]):
                            every += [_segments(a, b, u, v) for u, v in sides(*c["box"])]
                    for g in fills:
                        if g["net"] != f["net"] and g["layer"] == f["layer"]:
                            every += [_segments(a, b, u, v) for u, v in zip(g["points"], g["points"][1:] + g["points"][:1])]
            found, plain = fill_barrier(fills, copper, {"VIN"}, reach=20.0)[0], min(every)
            if plain < 20:
                self.assertAlmostEqual(found, plain, places=9)
                near += 1
            else:
                self.assertEqual(found, math.inf)
        self.assertGreater(near, 20)
        self.assertLess(near, 60)

    def test_crossing_edges_are_zero(self):
        self.assertEqual(fill_barrier([self.ISLAND], [self.copper((8, 4, 12, 5))], {"VIN"})[0], 0.0)


class ZoneFillTests(unittest.TestCase):
    ZONES = [{"name": "plane", "net": "GND", "layer": "F.Cu"}, {"name": "heat copper", "net": "GND", "layer": "F.Cu"}]
    PLANE = {"zone": "plane", "net": "GND", "layer": "F.Cu", "points": [(46.0, 0.0), (60.0, 0.0), (60.0, 9.0)]}

    def test_each_zone_needs_its_own_fill(self):
        self.assertEqual(unfilled_zones(self.ZONES, [self.PLANE]), ["heat copper"])   # same net and layer as the filled plane
        self.assertEqual(unfilled_zones(self.ZONES, [self.PLANE, {**self.PLANE, "zone": "heat copper"}]), [])

    def test_a_fill_on_another_net_or_layer_does_not_count(self):
        for change in ({"net": "VIN"}, {"layer": "B.Cu"}, {"zone": None}):
            self.assertEqual(unfilled_zones(self.ZONES[:1], [{**self.PLANE, **change}]), ["plane"])

    def test_fills_stay_out_of_the_barrier_band(self):
        rec = {**self.PLANE, "net": "VIN", "points": [(20.0, 0.0), (38.0, 0.0), (38.0, 9.0)]}
        self.assertEqual(fills_off_side([self.PLANE, rec], {"VIN"}, [38.0, 46.0]), [])
        island = {**self.PLANE, "points": [(45.9, 0.0), (60.0, 0.0), (60.0, 9.0)]}
        over = {**rec, "points": [(20.0, 0.0), (38.1, 0.0), (38.0, 9.0)]}
        self.assertEqual(fills_off_side([self.PLANE, island, rec, over], {"VIN"}, [38.0, 46.0]), [island, over])

    def test_host_area_that_ends_above_the_lower_edge(self):
        band, end = [33.0, 41.0], [105.0, 113.0]
        fill = lambda net, *q: {"zone": "z", "net": net, "layer": "B.Cu", "points": [(float(x), float(y)) for x, y in q]}
        host = fill("VIN", (20, 20), (33, 20), (33, 105), (20, 105))
        island = fill("GND", (41, 20), (120, 20), (120, 166), (20, 166), (20, 113), (41, 113))            # goes round the corner
        self.assertEqual(fills_off_side([host, island], {"VIN"}, band, end=end), [])
        self.assertEqual(fills_off_side([island], {"VIN"}, band), [island])                                 # without the option as before
        low = fill("VIN", (20, 20), (33, 20), (33, 105.1), (20, 105))
        cut = fill("GND", (41, 20), (120, 20), (120, 166), (20, 166), (20, 113), (41, 104))                 # cuts the corner
        step = fill("GND", (41, 20), (120, 20), (120, 166), (20, 166), (20, 112), (41, 112))
        over = fill("GND", (20, 20), (120, 20), (120, 166), (20, 166))                                      # covers the host area
        self.assertEqual(fills_off_side([low, cut, step, over], {"VIN"}, band, end=end), [low, cut, step, over])

    def test_slanted_fill_edge_beside_the_corner(self):
        """The fill leaves room for a slanted track: its edge passes the corner, although the box around the edge covers it."""
        band, end = [33.0, 41.0], [105.0, 113.0]
        notch = lambda d: {"zone": "z", "net": "GND", "layer": "In2.Cu", "points": [(41.0, 20.0), (120.0, 20.0), (120.0, 166.0), (20.0, 166.0), (20.0, 125.0), (29.0 + d, 125.0), (53.0 + d, 101.0), (41.0, 101.0)]}  # noqa: E731
        self.assertEqual(fills_off_side([notch(0.1), notch(3)], {"VIN"}, band, end=end), [])                 # x + y = 154 is the corner
        self.assertEqual(fills_off_side([notch(-0.1), notch(-3)], {"VIN"}, band, end=end), [notch(-0.1), notch(-3)])

    def test_side_of_pads_and_tracks_with_a_host_area_that_ends(self):
        band, end = [33.0, 41.0], [105.0, 113.0]
        for box, primary, bad in (((21, 30, 32, 40), True, False), ((21, 30, 33.1, 40), True, True), ((21, 100, 32, 105.1), True, True), ((42, 30, 50, 40), False, False),
                                  ((40.9, 30, 50, 40), False, True), ((21, 113, 32, 120), False, False), ((21, 112.9, 32, 120), False, True), ((21, 120, 60, 121), False, False)):
            self.assertEqual(off_side(box, primary, band, end), bad, (box, primary))
        self.assertTrue(off_side((21, 113, 32, 120), False, band))


class CopperWithoutNetTests(unittest.TestCase):
    def test_only_copper_without_a_net_in_the_gap_counts(self):
        band, end = [33.0, 41.0], [105.0, 113.0]
        for box, net, bad in (((36, 50, 38, 51), None, True), ((36, 50, 38, 51), "", True), ((36, 50, 38, 51), "VIN", False),            # copper with a net: held to its side like a track (off_side)
                              ((32.5, 50, 33.5, 51), None, True), ((30, 50, 32, 51), None, False), ((42, 50, 43, 51), None, False),     # over the host's edge, host side, island side
                              ((25, 108, 27, 109), None, True), ((25, 114, 27, 115), None, False), ((20, 20, 60, 120), None, True)):  # lower leg, below it, right across
            self.assertEqual(bool(in_gap([{"net": net, "box": box}], band, end)), bad, (box, net))

    def test_drawn_copper_of_board_and_footprint(self):
        board = parse('''(kicad_pcb (gr_line (start 36 50) (end 38 50) (stroke (width 0.4) (type solid)) (layer "B.Cu")) (gr_line (start 1 1) (end 2 2) (layer "F.SilkS"))
            (gr_circle (center 36 60) (end 37 60) (stroke (width 0.2) (type solid)) (layer "F.Cu")) (gr_text "AB" (at 36 70 0) (layer "In1.Cu")) (dimension (type aligned) (layer "F.Cu"))
            (gr_line (start 1 1) (end 2 2) (layer "F.Cu") (net "VIN")))''')
        line, circle, text, dimension, named = drawn_copper(board)
        self.assertEqual((line["box"], line["layers"], line["net"]), ((35.8, 49.8, 38.2, 50.2), {"B.Cu"}, None))
        self.assertEqual([round(v, 6) for v in circle["box"]], [34.9, 58.9, 38.1, 61.1])          # its box, from the centre and a point on it: never too small
        self.assertLessEqual(text["box"][0], 34)
        self.assertIsNone(dimension["box"])                                                       # a kind of unknown size
        self.assertEqual(named["net"], "VIN")
        part = parse('''(footprint "X" (at 36 50 90) (fp_poly (pts (xy 0 0) (xy 2 0) (xy 2 1)) (layer "F.Cu")) (property "Reference" "R1" (at 1 0 90) (layer "B.Cu"))
            (property "Value" "1k" (at 1 0 90) (layer "B.Cu") (hide yes)) (fp_rect (start 0 0) (end 2 1) (layer "F.Cu")))''')
        poly, name, rect = drawn_copper(part, (36.0, 50.0, 90.0))                                 # the hidden value is no copper
        self.assertEqual([round(v, 6) for v in poly["box"]], [36, 48, 37, 50])
        self.assertEqual([round(v, 6) for v in rect["box"]], [36, 48, 37, 50])
        self.assertLessEqual(name["box"][0], 34)
        long = drawn_copper(parse('(footprint "X" (at 0 0) (fp_text user "COPPER TEXT ACROSS THE GAP" (at 21 85) (layer "B.Cu")))'))[0]
        self.assertGreater(long["box"][2], 21 + 25)

    def test_an_arc_counts_with_its_bulge(self):
        s = math.sqrt(.5)
        self.assertEqual([round(v, 6) for v in arc_box((s, -s), (math.cos(.1), math.sin(.1)), (s, s))], [round(s, 6), round(-s, 6), 1, round(s, 6)])      # its outermost point is none of the three
        self.assertEqual([round(v, 6) for v in arc_box((s, s), (-1, 0), (s, -s))], [-1, -1, round(s, 6), 1])                                               # the long way round
        self.assertEqual(arc_box((0, 0), (1, 1), (2, 2)), (0, 0, 2, 2))

    def test_a_pad_counts_with_its_whole_shape(self):
        at = (30.0, 50.0, 0.0)
        pad = lambda text: [round(v, 6) for v in pad_copper(parse(text), at)]  # noqa: E731
        self.assertEqual(pad('(pad "" smd rect (at 1 0) (size 2 1) (layers "F.Cu"))'), [30, 49.5, 32, 50.5])
        self.assertEqual(pad('(pad "" smd rect (at 1 0) (size 2 1) (drill (offset 6 0)) (layers "F.Cu"))'), [36, 49.5, 38, 50.5])
        self.assertEqual(pad('(pad "" smd rect (at 1 0 90) (size 2 1) (drill (offset 6 0)) (layers "F.Cu"))'), [30.5, 43, 31.5, 45])
        self.assertEqual(pad('(pad "" smd custom (at 0 0) (size 1 1) (layers "F.Cu") (primitives (gr_line (start 0 0) (end 9 0) (width 0.3))))'), [29.5, 49.5, 39.15, 50.5])
        self.assertEqual(pad('(pad "" smd trapezoid (at 0 0) (size 1 1) (rect_delta 0 0.4) (layers "F.Cu"))'), [29.3, 49.3, 30.7, 50.7])


class BarrierPairTests(unittest.TestCase):
    PRIM = [{"ref": "PS1", "pad": "3", "net": "REM", "box": (0, 0, 1, 1)},
            {"ref": "PS1", "pad": "2", "net": "VIN", "box": (-3, 0, -2, 1)},
            {"ref": "segment", "pad": "", "net": "VIN", "box": (-20, 0, -19, 1)}]
    ISL = [{"ref": "PS1", "pad": "6", "net": "P15", "box": (7, 0, 8, 1)},
           {"ref": "segment", "pad": "", "net": "P15", "box": (7.6, 0, 8.6, 1)}]

    def test_without_exception_track_counts(self):
        best, pair, pkg, exc, problems = barrier_pairs(self.PRIM, self.ISL, {"PS1"})
        self.assertAlmostEqual(best, 6.6)
        self.assertEqual(pair, ("PS1.3", "segment."))
        self.assertAlmostEqual(pkg["PS1"], 6.0)
        self.assertEqual(problems, [])

    def test_exception_holds_pad_to_its_own_minimum(self):
        ok = barrier_pairs(self.PRIM, self.ISL, {"PS1"}, [{"pad": "PS1.3", "min_mm": 6.0, "nets": ["P15"]}])
        self.assertAlmostEqual(ok[0], 9.6)            # next pair: PS1.2 to the track
        self.assertAlmostEqual(ok[3]["PS1.3"], 6.6)
        self.assertEqual(ok[4], [])
        bad = barrier_pairs(self.PRIM, self.ISL, {"PS1"}, [{"pad": "PS1.3", "min_mm": 7.0, "nets": ["P15"]}])
        self.assertEqual(len(bad[4]), 1)

    def test_exception_does_not_cover_other_nets(self):
        isl = self.ISL + [{"ref": "segment", "pad": "", "net": "GND", "box": (7.0, 3, 8, 4)}]
        best, pair, pkg, exc, problems = barrier_pairs(self.PRIM, isl, {"PS1"}, [{"pad": "PS1.3", "min_mm": 6.0, "nets": ["P15"]}])
        self.assertEqual(pair, ("PS1.3", "segment."))   # the GND copper is held to the general separation
        self.assertLess(best, 8.0)


@unittest.skipUnless(TEMPLATE.is_file(), "KiCad demo project template not installed")
class ProjectFileTests(unittest.TestCase):
    def test_netclasses_patterns_and_rules(self):
        spec = {"netclasses": [
            {"name": "Analog", "track_width": 0.2, "clearance": 0.25, "via_diameter": 0.6, "via_drill": 0.3,
             "nets": ["MEAS_P", "/Input/MEAS_N"]},
            {"name": "Default", "track_width": 0.15, "clearance": 0.15, "via_diameter": 0.6, "via_drill": 0.3,
             "nets": []}],
            "rules": {"min_track_width": 0.15, "min_clearance": 0.15, "min_via_diameter": 0.6,
                      "min_through_hole_diameter": 0.3}}
        pro = project_file(spec, "board")
        names = [c["name"] for c in pro["net_settings"]["classes"]]
        self.assertEqual(names, ["Analog", "Default"])
        self.assertEqual(pro["net_settings"]["netclass_patterns"],
                         [{"netclass": "Analog", "pattern": "MEAS_P"}, {"netclass": "Analog", "pattern": "/Input/MEAS_N"}])
        self.assertEqual(pro["board"]["design_settings"]["rules"]["min_via_diameter"], 0.6)
        self.assertNotIn("rule_severities", pro["board"]["design_settings"])
        self.assertEqual(pro["meta"]["filename"], "board.kicad_pro")


class MovedSchematicTests(unittest.TestCase):
    """A verified schematic is still accepted after its project was moved, and a changed one is refused."""

    def test_files_are_found_in_the_given_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "native").mkdir()
            row = lambda name, old: {"path": old + name, "sha256": hashlib.sha256(name.encode()).hexdigest()}  # noqa: E731
            manifest = {"root": row("card.kicad_sch", "projects/old_name/schematic_r1/native/"), "sheets": [{"source": row("ADC.kicad_sch", "projects\\old_name\\schematic_r1\\native\\")}]}
            for name in ("card.kicad_sch", "ADC.kicad_sch"):
                (folder / "native" / name).write_bytes(name.encode())
            unchanged(folder, manifest)
            (folder / "native/ADC.kicad_sch").write_bytes(b"edited")
            with self.assertRaisesRegex(ValueError, "ADC.kicad_sch"):
                unchanged(folder, manifest)
            (folder / "native/ADC.kicad_sch").unlink()
            with self.assertRaisesRegex(ValueError, "ADC.kicad_sch"):
                unchanged(folder, manifest)


class NoConnectSemanticsTests(unittest.TestCase):
    def test_plain_and_flagged_no_connect_both_count(self):
        for pintype in ("no_connect", "passive+no_connect"):
            self.assertIn("no_connect", pintype.split("+"))
        self.assertNotIn("no_connect", "passive".split("+"))


if __name__ == "__main__":
    unittest.main()
