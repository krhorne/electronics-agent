"""Sources, traces, site and limits of tools.emi against values worked out by hand or known from textbooks. The solver itself: python -m tools.emi check"""
import math
import unittest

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


if __name__ == "__main__":
    unittest.main()
