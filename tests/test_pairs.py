"""USB and Ethernet pairs: names, impedance against exact and published formulas, and boards written here with one fault each. The boards need KiCad."""
import json
from math import exp, log, pi, sqrt, tanh
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.pcb import pairs
from tools.pcb.pairs import half, impedance, in_a_row, judge, kind, partner

ROOT = Path(__file__).resolve().parents[1]
STACK = [("F.Mask", "Top Solder Mask", .015, 3.8), ("F.Cu", "copper", .035, None), ("dielectric 1", "prepreg", .2104, 4.4), ("In1.Cu", "copper", .0152, None), ("dielectric 2", "core", 1.065, 4.6),
         ("In2.Cu", "copper", .0152, None), ("dielectric 3", "prepreg", .2104, 4.4), ("B.Cu", "copper", .035, None), ("B.Mask", "Bottom Solder Mask", .015, 3.8)]


def rows(*layers):
    return [dict(name=n, type=t, mm=m, er=e) for n, t, m, e in layers]


# ---- formulas to compare with ----
def microstrip(w, s, h, er):
    """Two traces without thickness over ground: Hammerstad and Jensen 1980, Kirschning and Jansen 1984; good to about 1 %."""
    u, g = w / h, s / h
    a = 1 + log((u ** 4 + (u / 52) ** 2) / (u ** 4 + .432)) / 49 + log(1 + (u / 18.1) ** 3) / 18.7
    e = (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u) ** (-a * .564 * ((er - .9) / (er + 3)) ** .053)
    z = 376.73 / (2 * pi) * log((6 + (2 * pi - 6) * exp(-(30.666 / u) ** .7528)) / u + sqrt(1 + (2 / u) ** 2)) / sqrt(e)
    b = .747 * er / (.15 + er)
    odd = (.5 * (er + 1) + .7287 * (e - .5 * (er + 1)) * (1 - exp(-.179 * u)) - e) * exp(-(b - (b - .207) * exp(-.414 * u)) * g ** (.593 + .694 * exp(-.562 * u))) + e
    q2, q3 = 1 + .7519 * g + .189 * g ** 2.31, .1975 + (16.6 + (8.4 / g) ** 6) ** -.387 + log(g ** 10 / (1 + (g / 3.4) ** 10)) / 241
    q4 = 2 * .8695 * u ** .194 / q2 / (exp(-g) * u ** q3 + (2 - exp(-g)) * u ** -q3)
    q5, q6 = 1.794 + 1.14 * log(1 + .638 / (g + .517 * g ** 2.43)), .2305 + log(g ** 10 / (1 + (g / 5.8) ** 10)) / 281.3 + log(1 + .598 * g ** 1.154) / 5.1
    q9 = log((10 + 190 * g * g) / (1 + 82.3 * g ** 3)) * (exp(-6.5 - .95 * log(g) - (g / .15) ** 5) + 1 / 16.5)
    return 2 * z * sqrt(e / odd) / (1 - z / 376.73 * sqrt(e) * (q4 - q5 / q2 * exp(log(u) * q6 * u ** -q9)))


def stripline(w, s, b, er):
    """Two traces without thickness in the middle between two grounds: exact (Cohn 1955)."""
    def k_(k):
        x, y = 1, sqrt(1 - k * k)
        while abs(x - y) > 1e-13:
            x, y = (x + y) / 2, sqrt(x * y)
        return pi / 2 / x
    k = tanh(pi * w / 2 / b) / tanh(pi * (w + s) / 2 / b)
    return 60 * pi / sqrt(er) * k_(sqrt(1 - k * k)) / k_(k)


class NameTests(unittest.TestCase):
    def test_partners(self):
        for both in ("USB_D_P USB_D_N", "USB_D+ USB_D-", "USB_DP USB_DM", "USB_DP USB_DN", "/Host/HOST_DP /Host/HOST_DN", "ETH_TXP ETH_TXN", "ETH_RXP_1 ETH_RXN_1", "MDI0_P MDI0_N", "MDI_P0 MDI_N0",
                     "TX+ TX-", "TD_P TD_N", "USB_DP_C USB_DN_C", "LINE_P LINE_N", "line_p line_n", "BI_DA+ BI_DA-", "Net-(U3-D+) Net-(U3-D-)", "/A/Net-(U3-USB_DP) /A/Net-(U3-USB_DM)", "TRD1P TRD1N"):
            a, b = both.split()
            nets = {a, b, "GND"}
            self.assertEqual((partner(a, nets), partner(b, nets), half(a, nets), half(b, nets)), (b, None, False, False), a)

    def test_not_a_pair(self):
        for both in ("CHG_CP CHG_CN", "REFP_SET REFN_SET", "VIN_P VOUT_N", "/A/USB_DP /B/USB_DM", "LAMP LAMN"):
            a, b = both.split()
            self.assertIsNone(partner(a, {a, b}), a)

    def test_kinds(self):
        for name, want in {"USB_D_P": "USB 2.0", "USB_DM": "USB 2.0", "HOST_DM": "USB 2.0", "D+": "USB 2.0", "Net-(J1-D-)": "USB 2.0", "USB_SSTX_P": "USB 3", "SSRX1+": "USB 3", "ETH_TXP": "Ethernet 100 Mbit", "TX+": "Ethernet 100 Mbit",
                           "MDI2_N": "Ethernet 100 Mbit", "RD_N": "Ethernet 100 Mbit", "LINE_P": None, "GAIN_N": None, "RS485_TX+": None, "CAN_TXP": None, "MEAS_P": None, "USB_5V": None}.items():
            self.assertEqual(kind(name), want, name)
        self.assertEqual(kind("MDI0_P", gigabit=True), "Ethernet 1 Gbit")
        self.assertEqual((kind("LINK_P", ethernet="LINK_."), kind("ETH_P", ethernet="LINK_."), kind("USB_DP", ethernet="LINK_."), kind("PORT_P", usb="PORT_.")), ("Ethernet 100 Mbit", None, "USB 2.0", "USB 2.0"))

    def test_half_pairs(self):
        for name in ("USB_DP", "USB_DM", "ETH_TXN", "Net-(U3-D+)", "MDI1_P"):
            self.assertTrue(half(name, {name, "GND"}), name)
        for name in ("PHY_RESET_N", "USB_FAULT_N", "ETH_INT_N", "USB_5V", "LINE_P", "DATA_SDI", "XTAL_OUT", "+5V", "VDDP"):
            self.assertFalse(half(name, {name, "GND"}), name)


class ImpedanceTests(unittest.TestCase):
    def test_on_the_outside(self):
        for w, s, h, er in ((.2, .15, .2104, 4.4), (.15, .2, .1, 4.4), (.8, .2, 1.5, 4.5)):
            z = impedance(rows(("F.Cu", "copper", .002, None), ("d", "dielectric", h, er), ("B.Cu", "copper", .035, None)), "F.Cu", w, s, ["B.Cu"])
            self.assertAlmostEqual(z / microstrip(w, s, h, er), 1, delta=.02)

    def test_between_two_grounds(self):
        for w, s, b, er in ((.12, .15, .4, 4.4), (.2, .3, .6, 4.4)):
            half_ = (b - .0005) / 2
            z = impedance(rows(("F.Cu", "copper", .035, None), ("a", "dielectric", half_, er), ("In1.Cu", "copper", .0005, None), ("b", "dielectric", half_, er), ("In2.Cu", "copper", .035, None)), "In1.Cu", w, s, ["F.Cu", "In2.Cu"])
            self.assertAlmostEqual(z / stripline(w, s, b, er), 1, delta=.02)

    def test_what_makes_it_lower(self):
        stack = rows(*[(n, "mask" if "Mask" in t else "copper" if t == "copper" else "dielectric", m, e) for n, t, m, e in STACK])
        z = lambda w=.2, s=.15, beside=None, stack=stack, layer="F.Cu", plane="In1.Cu": impedance(stack, layer, w, s, [plane], beside)  # noqa: E731
        self.assertEqual(z(), z(layer="B.Cu", plane="In2.Cu"))
        self.assertTrue(z() - 16 < z(w=.3) < z() - 11 and z(s=.12) < z() and z(beside=.15) < z(beside=.3) <= z() < z(stack=stack[1:-1]) < z() + 8)

    def test_without_data_there_is_no_number(self):
        none = rows(("F.Cu", "copper", .035, None), ("d", "dielectric", .2, None), ("B.Cu", "copper", .035, None))
        self.assertIsNone(impedance(none, "F.Cu", .2, .15, ["B.Cu"]))
        self.assertIsNone(impedance(rows(*STACK[1:4]), "F.Cu", .2, .15, []))


class RowTests(unittest.TestCase):
    def pair(self, plus, minus, a, b):
        line = lambda net, mm: dict(net=net, mm=mm, vias=0, points=[], lines=[], forks=[])  # noqa: E731
        return judge("USB 2.0", line(plus, a), line(minus, b), [])

    def test_differences_add_up_through_series_parts(self):
        for swapped in (False, True):
            two = ("C_DP", "C_DM") if not swapped else ("C_DM", "C_DP")
            found = [self.pair("USB_DP", "USB_DM", 20.8, 20), self.pair("C_DP", "C_DM", 10.7, 10)]
            pads = {"USB_DP": ["U1.1", "R1.1"], "USB_DM": ["U1.2", "R2.1"], two[0]: ["R1.2", "J1.1"], two[1]: ["R2.2", "J1.2"]}
            in_a_row(found, pads)
            self.assertEqual(found[0]["in_a_row"]["difference_mm"], .1 if swapped else 1.5)
            self.assertEqual(sum("series parts" in t for q in found for t in q["problems"]), 0 if swapped else 1)

    def test_a_chip_ends_the_line(self):
        found = [self.pair("USB_DP", "USB_DM", 20.8, 20), self.pair("C_DP", "C_DM", 10.7, 10)]
        in_a_row(found, {"USB_DP": ["U1.1"], "USB_DM": ["U1.2"], "C_DP": ["U1.3"], "C_DM": ["U1.4"]})
        self.assertEqual([q["problems"] for q in found], [[], []])


# ---- boards ----
def write(folder, lines, vias=(), grounds=(("In1.Cu", "GND", 0, 0, 100, 100),), stack=True, name="t", extra=()):
    """lines: (net, layer, width, [(x, y), ...]), a pad at both ends of each; extra: more of the board file's text."""
    layer = lambda n, t, m, e: f'\n\t\t\t(layer "{n}"\n\t\t\t\t(type "{t}")\n\t\t\t\t(thickness {m})' + (f"\n\t\t\t\t(epsilon_r {e})" if e else "") + "\n\t\t\t)"  # noqa: E731
    out = ['(kicad_pcb (version 20260206) (generator "pcbnew") (generator_version "10.0") (general (thickness 1.6)) (paper "A4")',
           '(layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user))',
           "\t(setup" + ("\n\t\t(stackup" + "".join(layer(*q) for q in STACK) + "\n\t\t)" if stack else "") + "\n\t\t(pad_to_mask_clearance 0)\n\t)"]
    ends = [(net, l, w, q) for net, l, w, pts in lines for q in (pts[0], pts[-1])]
    out += [f'(footprint "t:p" (layer "F.Cu") (at {x} {y}) (property "Reference" "J{k}" (at 0 0) (layer "F.SilkS")) (attr smd) (pad "1" smd circle (at 0 0) (size {w} {w}) (layers "{l}") (net "{net}")))' for k, (net, l, w, (x, y)) in enumerate(ends)]
    out += [f'(segment (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (width {w}) (layer "{l}") (net "{net}"))' for net, l, w, pts in lines for a, b in zip(pts, pts[1:])]
    out += [f'(via (at {x} {y}) (size 0.45) (drill 0.2) (layers "F.Cu" "B.Cu") (net "{net}"))' for net, x, y in vias]
    out += extra
    for l, net, x1, y1, x2, y2 in grounds:
        ring = f"(pts (xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2}))"
        out.append(f'(zone (net "{net}") (layer "{l}") (hatch edge 0.5) (connect_pads (clearance 0.2)) (min_thickness 0.2) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3)) (polygon {ring}) (filled_polygon (layer "{l}") {ring}))')
    path = Path(folder) / f"{name}.kicad_pcb"
    path.write_text("\n".join(out + ['(gr_rect (start 0 0) (end 100 100) (stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts"))', ")"]), encoding="utf-8")
    return path


def two(names=("USB_D_P", "USB_D_N"), width=.22, gap=.15, end=40, more=0, y=20):
    return [(names[0], "F.Cu", width, [(10, y), (end, y)]), (names[1], "F.Cu", width, [(10, y + width + gap), (end + more, y + width + gap)])]


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real KiCad")
class BoardTests(unittest.TestCase):
    def found(self, *a, options={}, **k):
        from tools.pcb.route_review import review
        with tempfile.TemporaryDirectory() as tmp:
            return review(write(tmp, *a, **k), **options)

    def problems(self, *a, **k):
        q, = self.found(*a, **k)["fast_pairs"]
        return q["problems"]

    def test_a_good_pair_passes(self):
        q, = self.found(two(more=.9))["fast_pairs"]
        self.assertEqual((q["problems"], q["mm"], q["kind"]), ([], [30, 30.9], "USB 2.0"))
        self.assertEqual((q["pieces"][0]["gap_mm"], q["pieces"][0]["planes"]), (.15, ["In1.Cu"]))
        self.assertTrue(88 < q["pieces"][0]["ohm"] < 96, q)
        self.assertEqual(self.problems(two(("ETH_TXP", "ETH_TXN"), .2, .18, 38)), [])

    def test_each_fault_is_named(self):
        P, N = "USB_D_P", "USB_D_N"
        for want, a, k in (
                ("length differs by 1.4 mm", [two(more=1.4)], {}),
                ("ohm on F.Cu over", [two(width=.4)], {}),
                ("5 and 5 vias, at most 4", [two(), [(n, x, y) for n, y in ((P, 20), (N, 20.37)) for x in (12, 14, 16, 18, 20)]], {}),
                ("1 and 0 vias: should be the same", [two(), [(P, 12, 20)]], {}),
                ("USB_D_P branches at (25.0, 20.0)", [two() + [(P, "F.Cu", .22, [(25, 20), (25, 17)])]], {}),
                ("branches at (25.0, 20.0)", [[(P, "F.Cu", .22, [(10, 20), (25, 20), (40, 20)]), two()[1], (P, "F.Cu", .22, [(25, 20), (25, 17)])]], {}),
                ("no ground under 6.0 mm", [two()], dict(grounds=(("In1.Cu", "GND", 0, 0, 20, 100), ("In1.Cu", "GND", 26, 0, 100, 100)))),
                ("area on In1.Cu there is not ground", [two()], dict(grounds=(("In1.Cu", "GND", 0, 0, 20, 100), ("In1.Cu", "+5V", 20, 0, 100, 100)))),
                ("lines run apart for 9.5", [[two()[0], (N, "F.Cu", .22, [(10, 20.37), (24, 20.37), (24, 22), (34, 22), (34, 20.37), (40, 20.37)])]], {}),
                ("never beside each other", [[two()[0], (N, "B.Cu", .22, [(10, 20.37), (40, 20.37)])]], {}),
                ("mm to CLK", [two() + [("CLK", "F.Cu", .2, [(15, 19.4), (35, 19.4)])]], {}),
                ("only one of the two lines has a piece 0.22 and 0.3 mm wide", [[two()[0], (N, "F.Cu", .3, [(10, 20.41), (40, 20.41)])]], {}),
                ("impedance NOT checked", [two()], dict(stack=False))):
            with self.subTest(want):
                self.assertIn(want, " | ".join(self.problems(*a, **k)))

    def test_ethernet_has_its_own_limits(self):
        names = "ETH_TXP", "ETH_TXN"
        good = dict(names=names, width=.2, gap=.18, end=38)
        self.assertIn("at most 0 in each line", " ".join(self.problems(two(**good), [(names[0], 12, 20), (names[1], 12, 20.38)])))
        self.assertIn("61 mm long, at most 51", " ".join(self.problems(two(**{**good, "end": 71}))))
        self.assertIn("closer than 3 trace widths", " ".join(self.problems(two(**good), grounds=(("In1.Cu", "GND", 0, 0, 100, 100), ("F.Cu", "GND", 0, 0, 100, 19.6)))))
        self.assertEqual(self.problems(two(**good, more=.8)), [])
        self.assertIn("at most 0.508", " ".join(self.problems(two(**good, more=.8), options=dict(gigabit=True))))

    def test_names_that_nobody_would_check(self):
        r = self.found([("USB_DP", "F.Cu", .2, [(10, 20), (40, 20)]), ("USBC_DM", "F.Cu", .2, [(10, 20.4), (40, 20.4)])])
        self.assertEqual((r["fast_pairs"], r["half_pairs"]), ([], ["USBC_DM", "USB_DP"]))

    def test_the_kicad_rules_in_the_standards(self):
        """The rules that docs/engineering-standards.md tells everybody to copy, in KiCad itself; and the names that KiCad does not see."""
        from tools.kicad_cli import KiCad
        rules = (ROOT / "docs/engineering-standards.md").read_text(encoding="utf-8").split("```lisp\n")[1].split("```")[0]
        names = {"USB_D_P": "USB_D_N", "USB_D+": "USB_D-", "ETH_TX_P": "ETH_TX_N", "USB_DP": "USB_DM", "USB_DP_C": "USB_DN_C", "Net-(U3-D+)": "Net-(U3-D-)"}
        def drc(lines, vias=()):
            with tempfile.TemporaryDirectory() as tmp:
                path, out = write(tmp, lines, vias), Path(tmp) / "drc.json"
                path.with_suffix(".kicad_dru").write_text(rules, encoding="utf-8")
                subprocess.run([str(KiCad().executable), "pcb", "drc", "--severity-all", "--format", "json", "-o", str(out), str(path)], check=True, capture_output=True, stdin=subprocess.DEVNULL)
                return json.loads(out.read_text())["violations"]
        for more, blind in ((1.4, {"USB_DP", "USB_DP_C", "Net-(U3-D+)"}), (.8, set(names))):
            hits = [v for v in drc([q for i, n in enumerate(names.items()) for q in two(n, more=more, y=10 + 5 * i)]) if v["type"] == "skew_out_of_range"]
            self.assertEqual({n for n in names if any(f"[{n}]" in i["description"] or f"[{names[n]}]" in i["description"] for v in hits for i in v["items"])}, set(names) - blind)
        kinds = lambda *a: {v["type"] for v in drc(*a)}  # noqa: E731
        both = lambda n, xs: [(q, x, y) for x in xs for q, y in zip(n, (20, 20.37))]  # noqa: E731
        usb, eth = ("USB_D_P", "USB_D_N"), ("ETH_TX_P", "ETH_TX_N")
        self.assertEqual([("too_many_vias" in kinds(two(n), both(n, xs))) for n, xs in ((usb, (12, 14, 16, 18)), (usb, (12, 14, 16, 18, 20)), (eth, ()), (eth, (12,)))], [False, True, False, True])
        away = [two()[0], ("USB_D_N", "F.Cu", .22, [(10, 20.37), (24, 20.37), (24, 22), (34, 22), (34, 20.37), (40, 20.37)])]
        self.assertEqual([("diff_pair_uncoupled_length_too_long" in kinds(q)) for q in (two(), away)], [False, True])


if __name__ == "__main__":
    unittest.main()
