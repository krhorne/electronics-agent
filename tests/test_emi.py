"""Sources, traces, site and limits of tools.emi against values worked out by hand or known from textbooks. The solver itself: python -m tools.emi check"""
import base64
import json
import math
from pathlib import Path
import tempfile
import unittest
import zlib

try:
    import numpy as np
    from tools.emi import site, wires
except ImportError:
    np = None


@unittest.skipIf(np is None, "numpy is missing")
class SiteTests(unittest.TestCase):
    def test_lines_of_a_trapezoid_are_those_of_its_fourier_sum(self):
        clock, ramp, n = 20e6, 4e-9, 1 << 16
        t = np.arange(n) / n / clock
        wave = np.interp(t, [0, ramp, 0.5 / clock, 0.5 / clock + ramp, 1 / clock], [0, 3.3, 3.3, 0, 0])
        lines = abs(np.fft.rfft(wave)) * 2 / n
        for k in (1, 3, 5, 7, 9):
            self.assertAlmostEqual(float(site.harmonic(k * clock, clock, 3.3, ramp, duty=(0.5, 0.5))), lines[k], places=3)

    def test_microstrip(self):
        z, eff = site.microstrip(3.0, 1.6, 4.4)             # the well-known 50 ohm line on 1.6 mm FR4
        self.assertAlmostEqual(z, 50, delta=1.5)
        self.assertAlmostEqual(eff, 3.3, delta=.1)

    def test_a_matched_line_shows_its_load(self):
        self.assertAlmostEqual(abs(site.through(50, 50, 3.3, 0.1, 3e8) - 50), 0, places=6)
        quarter = wires.C0 / 3e8 / math.sqrt(3.3) / 4
        self.assertAlmostEqual(site.through(100, 50, 3.3, quarter, 3e8).real, 25, places=3)

    def test_limits(self):
        self.assertEqual([site.limit(f, "EN 55032 B") for f in (30e6, 230e6, 231e6)], [40, 40, 47])
        self.assertEqual([site.limit(f, "FCC B") for f in (88e6, 100e6, 300e6, 970e6)], [40, 43.5, 46, 54])
        for f, microvolts in ((50e6, 90), (100e6, 150), (300e6, 210), (970e6, 300)):              # 47 CFR 15.109 (b), 10 m
            self.assertAlmostEqual(site.limit(f, "FCC A"), 20 * math.log10(microvolts * 10 / 3), delta=.1)
        with self.assertRaises(ValueError):
            site.limit(1.1e9)

    def test_a_short_dipole_far_away(self):
        w = wires.Wires()
        nodes = w.wire([(0, 0, 5), (0, 0, 5.05), (0, 0, 5.1)], 1e-4, 0.05)
        w.ready()
        f, current = 30e6, np.array([1.0 + 0j])
        self.assertEqual(len(nodes), 3)
        # a triangle of 1 A over 0.1 m has a moment of 0.05 A m; E = 60 pi I l / (lambda r) broadside
        got = site.strongest(w, current, f, np.array([[1000.0, 0, 5.05]]), floor=False)
        self.assertAlmostEqual(got / (60 * math.pi * 0.05 / (wires.C0 / f) / 1000), 1, delta=.01)

    def test_dbuv_is_effective(self):
        self.assertAlmostEqual(float(site.dbuv(math.sqrt(2) * 100e-6)), 40, places=6)


@unittest.skipIf(np is None, "numpy is missing")
class FloorTests(unittest.TestCase):
    """A wire that touches the metal floor is joined to it. It once was not: a computer's earth had no effect, without a word."""
    f = 100e6

    def ohms(self, lines, source, floor):
        w = wires.Wires()
        for points in lines:
            w.wire(points, 1e-3, .05)
        w.ready()
        b, v = w.at(w.node(source)), np.zeros(len(w.B), complex)
        v[b] = 1
        return w, 1 / w.solve(w.matrix(self.f, floor), v)[b]

    def test_a_wire_down_to_the_floor_is_half_of_the_wire_with_its_image(self):
        for name, line in (("rod", [(0, 0, 0), (0, 0, .7)]), ("bent wire", [(0, 0, 0), (0, 0, .4), (1.1, 0, .4)]), ("bow with two feet", [(0, 0, 0), (0, 0, .5), (.6, 0, .5), (.6, 0, 0)])):
            image = [(x, y, -z) for x, y, z in reversed(line)]
            with self.subTest(name):
                on = self.ohms([line], (0, 0, 0), True)[1]
                whole = self.ohms([image + line[1:]] if name != "bow with two feet" else [image[1:] + line[1:] + [image[1]]], (0, 0, 0), False)[1]
                self.assertLess(abs(on - whole / 2), .02 * abs(whole / 2))

    def test_a_bow_is_a_closed_loop_only_with_both_feet_on_the_floor(self):
        bow = lambda z: self.ohms([[(0, 0, 0), (0, 0, .1), (.1, 0, .1), (.2, 0, .1), (.2, 0, z)]], (.1, 0, .1), True)[1]  # noqa: E731
        self.f = 10e6
        self.assertGreater(bow(0).imag, 0)                                     # a coil
        self.assertLess(bow(.01).imag, -1000)                                  # one foot 1 cm up: a small capacitor

    def test_several_wires_with_one_foot(self):
        w, _ = self.ohms([[(0, 0, 0), (0, 0, .4)], [(0, 0, 0), (.4, 0, .4)], [(0, 0, 0), (-.4, 0, .4)]], (0, 0, .2), True)
        k = w.node((0, 0, 0))
        self.assertEqual((len(w.basis[k]), k in w.foot), (2, True))           # three wires and the floor: three currents
        with self.assertRaises(AssertionError):
            w.at(k)

    def test_without_a_floor_an_end_at_zero_stays_open(self):
        low = self.ohms([[(0, 0, 0), (0, 0, .7), (0, 0, 1.4)]], (0, 0, .7), False)
        high = self.ohms([[(0, 0, 5), (0, 0, 5.7), (0, 0, 6.4)]], (0, 0, 5.7), False)[1]
        self.assertAlmostEqual(abs(low[1] / high - 1), 0, places=6)
        w = low[0]
        i = w.solve(w.matrix(self.f), w.wave(self.f, (0, 0, 1), (1, 0, 0)))
        self.assertLess(abs(i[w.foot[w.node((0, 0, 0))]]), 1e-9 * abs(i).max())

    def test_a_low_bow_has_the_inductance_of_half_a_rectangle(self):
        a, h, r = 1.0, .1, 1e-3
        w = wires.Wires()
        w.wire([(0, 0, 0), (0, 0, h), (a / 2, 0, h), (a, 0, h), (a, 0, 0)], r, .05)
        w.ready()
        b, v, f = w.at(w.node((a / 2, 0, h))), np.zeros(len(w.B), complex), 1e6
        v[b] = 1
        got = (1 / w.solve(w.matrix(f, True), v)[b]).imag / (2 * math.pi * f)
        b, d = 2 * h, math.hypot(a, 2 * h)                                     # Grover: rectangle of round wire, current on the surface
        whole = wires.MU / math.pi * (a * math.log(2 * a / r) + b * math.log(2 * b / r) - a * math.asinh(a / b) - b * math.asinh(b / a) + 2 * d - 2 * (a + b))
        self.assertAlmostEqual(got / (whole / 2), 1, delta=.01)

    def test_what_goes_in_comes_out_above_the_floor(self):
        """A card on a table with a cable down to an earthed computer: fed power against the power far away, summed over the half sphere."""
        w = wires.Wires()
        w.wire([(0, 0, .8), (.5, 0, .8), (1.5, 0, .8), (1.5, 0, 0)], 1e-3, .05)
        w.ready()
        b, v = w.at(w.node((.5, 0, .8))), np.zeros(len(w.B), complex)
        v[b] = 1
        i, k = w.solve(w.matrix(self.f, True), v), 2 * math.pi * self.f / wires.C0
        m, out = w.moments(i), 0
        c, g = np.polynomial.legendre.leggauss(20)
        for z, weight in zip((c + 1) / 2, g / 2):
            for p in np.arange(40) * math.pi / 20:
                u = np.array([math.sqrt(1 - z * z) * math.cos(p), math.sqrt(1 - z * z) * math.sin(p), z])
                s = sum((n * np.exp(1j * k * (q @ u))[:, None]).sum(axis=0) for n, q in ((m, w.mid), (m * [-1, -1, 1], w.mid * [1, 1, -1])))
                out += weight * math.pi / 20 * float((abs(s - u * (s @ u)) ** 2).sum())
        out *= (k * wires.MU * wires.C0 / (4 * math.pi)) ** 2 / (2 * wires.MU * wires.C0)
        self.assertAlmostEqual(out / (.5 * i[b].real), 1, delta=.02)


@unittest.skipIf(np is None, "numpy is missing")
class SolverTests(unittest.TestCase):
    def test_the_textbook_cases(self):
        self.assertEqual([c["what"] for c in wires.checks() if not c["right"]], [])


@unittest.skipIf(np is None, "numpy is missing")
class ViewTests(unittest.TestCase):
    """The 3D page shows the numbers of the study and nothing else."""
    f = np.array([40e6, 100e6, 300e6]) if np else None

    def model(self, end=.6):
        w = wires.Wires()
        cable = w.wire([(0, 0, .8), (.2, 0, .8), (.5, 0, .8), (end, 0, .3)], 1e-3, .1)
        w.wire([(0, 0, .8), (-.1, 0, .8), (-.1, .1, .8)], 1e-3, .05)
        w.wire([(0, 0, .8), (0, -.1, .8)], 1e-3, .05)
        w.ready()
        V = np.zeros(len(w.B), complex)
        V[w.at(cable[1])] = 1
        return w, cable, np.array([w.solve(w.matrix(f, floor=True), V) for f in self.f])

    def back(self, data, packed, row, kind):
        a = np.frombuffer(zlib.decompress(base64.b64decode(packed)), np.uint8).reshape(len(self.f), -1, row)
        return np.cumsum(a, axis=-1, dtype=np.uint8) * data["step"] + data["low"][kind]

    def test_the_page_holds_the_field_and_the_currents_of_the_model(self):
        from tools import report_html
        from tools.emi import view
        w, cable, I = self.model()
        shown = view.layout("Down </script>", w, self.f, {"Clock": {"None": I, "Half": I / 2}}, {"USB <b>": cable[2]}, marks={"Board": (0, 0, .8)}, table=(-.4, .4, -.4, .4, .78))
        with tempfile.TemporaryDirectory() as d:
            page = view.write(Path(d) / "view", "Board <r1>", [shown], guesses={"Cautious": {"Clock": [2, 2, 4]}, "Expected": {"Clock": 1}}, lines=("Clock",))
            text = (page.parent / "data.js").read_text(encoding="utf-8")
            self.assertNotIn("</script", text)
            data = json.loads(text[len("const DATA="):-2])
            self.assertEqual((data["sources"], data["remedies"], data["guesses"], data["lines"], data["limit"], data["meant"]), (["Clock"], ["None", "Half"], ["Cautious", "Expected"], [True], [40, 40, 47], "limit for homes"))
            np.testing.assert_allclose(data["strength"], [[[6.02, 6.02, 12.04], [0, 0, 0]]])
            (one, half), = data["layouts"][0]["sets"]
            places = site.antennas(3, around=.6)
            want = [float(site.dbuv(site.strongest(w, i, f, places))) for i, f in zip(I, self.f)]
            np.testing.assert_allclose(one["test"], want, atol=.006)                               # as the study calculates it
            wide = view.layout("x", w, self.f, {"Clock": I}, {"USB": cable[2]}, radius=1)["fields"]["Clock", ""]["test"]
            np.testing.assert_allclose(wide, [float(site.dbuv(site.strongest(w, i, f, site.antennas(3, around=1)))) for i, f in zip(I, self.f)])
            np.testing.assert_allclose(np.subtract(one["test"], half["test"]), 6.02, atol=.011)
            dome = self.back(data, one["dome"], data["az"], "dome")
            for e, a in ((2, 0), (5, 13), (9, 40)):                                               # a point of the dome is an antenna at that place, for its elevation of 0 the same as in a test
                up, turn = math.radians(6 * e), math.radians(6 * a)
                r = 3.6 * np.array([math.cos(up) * math.cos(turn), math.cos(up) * math.sin(turn), math.sin(up)])
                for k, f in enumerate(self.f):
                    m, n = w.moments(I[k]), np.array([1, 1, -1])
                    field = (wires.field(m, w.mid, r[None], f) + wires.field(m * -n, w.mid * n, r[None], f))[0]
                    ways = (-math.sin(turn), math.cos(turn), 0), (-math.sin(up) * math.cos(turn), -math.sin(up) * math.sin(turn), math.cos(up))
                    self.assertAlmostEqual(dome[k, e, a], float(site.dbuv(max(abs(field @ np.array(v)) for v in ways))), delta=.26)
            self.assertEqual(len(set(dome[0, -1])), 1)
            way = data["layouts"][0]["cables"][0]
            self.assertEqual((way[0], way[-1], data["layouts"][0]["names"]), ([0, 0, .8], [.6, 0, .3], ["USB <b>"]))
            amps = self.back(data, one["amps"][0], len(way) - 1, "cables")[:, 0]
            for k in range(3):                                                                    # in the middle of a segment: the mean of the currents at its ends
                ends = [0 if n == cable[-1] else abs(I[k][w.at(n)]) for n in cable[1:]]
                self.assertAlmostEqual(amps[k, -1], float(site.dbuv((ends[-1] + ends[-2]) / 2)), delta=.26)
            self.assertEqual(len(data["layouts"][0]["rest"]), len(w.L) - len(way) + 1)
            self.assertNotRegex(page.read_text(encoding="utf-8"), r"https?:|<link")               # nothing is loaded from outside
            (title, inside), = report_html.views("[3D](view/index.html)", Path(d))
            self.assertIn("const DATA=", inside)
            self.assertNotIn("src=", inside)

    def test_the_limit_steps_where_the_rule_says(self):
        from tools.emi import view
        w, cable, I = self.model()
        with tempfile.TemporaryDirectory() as d:
            for rule, steps in (("EN 55032 B", {30: 40, 230: 47}), ("FCC B", {30: 40, 88: 43.5, 216: 46, 960: 54})):
                text = (view.write(d, "x", [view.layout("a", w, self.f, {"Clock": I}, {"USB": (.5, 0, .8)})], limit=rule).parent / "data.js").read_text(encoding="utf-8")
                now, found = None, {}
                for start, _, value in json.loads(text[len("const DATA="):-2])["bands"]:
                    if value != now:
                        found[start] = now = value
                self.assertEqual(found, steps)

    def test_what_is_wrong_is_refused(self):
        from tools.emi import view
        w, cable, I = self.model()
        good = dict(label="x", w=w, frequencies=self.f, currents={"Clock": I}, cables={"USB": cable[2]})
        lost = I.copy()
        lost[1, 2] = np.nan
        for change, words in ((dict(w=wires.Wires()), "ready"), (dict(frequencies=self.f[::-1]), "must rise"), (dict(frequencies=self.f / 10), "30 MHz"), (dict(currents={}), "at least one source"), (dict(cables={}), "one cable"),
                              (dict(currents={"Clock": I[:2]}), "one row for each"), (dict(currents={"Clock": lost}), "missing"), (dict(cables={"USB": cable[0]}), "USB: not in the middle"),
                              (dict(cables={"USB": (.51, 0, .8)}), "USB: not in the middle"), (dict(cables={"USB": cable[1], "LAN": cable[3]}), "the same wire"), (dict(radius=.4), "farther out")):
            with self.assertRaisesRegex(ValueError, words):
                view.layout(**{**good, **change})
        a, b = view.layout(**good), view.layout(**{**good, "currents": {"Converter": I}})
        for layouts, more, words in (([], {}, "no layout"), ([a, b], {}, "other frequencies, sources"), ([a], dict(lines=("Data",)), "no source Data"), ([a], dict(guesses={"Low": {}}), "every source"), ([a], dict(guesses={"Low": {"Clock": 0}}), "over 0")):
            with self.assertRaisesRegex(ValueError, words):
                view.write("nowhere", "x", layouts, **more)
        self.assertFalse(Path("nowhere").exists())


if __name__ == "__main__":
    unittest.main()
