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


if __name__ == "__main__":
    unittest.main()
