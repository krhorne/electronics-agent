import struct
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None


def cube(path, a, b):
    """A closed cube from a to b as binary STL."""
    v = [(x, y, z) for x in (a, b) for y in (a, b) for z in (a, b)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tri = [t for q in faces for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]
    data = bytes(80) + struct.pack("<I", len(tri))
    for t in tri:
        data += struct.pack("<12fH", 0, 0, 0, *(c for i in t for c in v[i]), 0)
    Path(path).write_bytes(data)


@unittest.skipIf(np is None, "needs numpy")
class RuleTests(unittest.TestCase):
    def test_the_simulation_is_required_for_every_ai(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("docs/engineering-standards.md", "AGENTS.md", ".claude/agents/ee-reviewer.md", ".codex/agents/ee-reviewer.toml", ".claude/skills/thermal-sim/SKILL.md"):
            text = " ".join((root / name).read_text(encoding="utf-8").split())
            self.assertRegex(text, r"(?i)3D heat simulation", name)
            self.assertIn("closed case", text, name)


class GeometryTests(unittest.TestCase):
    def test_cube_becomes_boxes(self):
        from tools.thermal.geometry import solid
        from tools.thermal.grid import Model
        m = Model(np.arange(0, 11.0), np.arange(0, 11.0), np.arange(0, 11.0))
        with tempfile.TemporaryDirectory() as d:
            cube(f"{d}/c.stl", 2, 7)
            s = solid(f"{d}/c.stl", m)
        want = np.zeros((10, 10, 10), bool)
        want[2:7, 2:7, 2:7] = True
        self.assertTrue((s == want).all())

    def test_text_stl_is_refused(self):
        from tools.thermal.geometry import solid
        with tempfile.TemporaryDirectory() as d:
            Path(f"{d}/t.stl").write_text("solid x\n" + " " * 100 + "endsolid x\n")
            with self.assertRaises(ValueError):
                solid(f"{d}/t.stl", None)

    def test_copper_with_a_hole_in_the_fill(self):
        from tools.thermal.geometry import copper_raster
        square = lambda a, b: [[a, a], [b, a], [b, b], [a, b]]          # noqa: E731
        got, via = copper_raster(dict(tracks=[], pads=[], vias=[[[9, 1], "GND"]], fills=[[1, square(1, 9), [square(3, 5)]]]), 10, 10, h=0.5)
        self.assertEqual(got.shape, (2, 20, 20))
        self.assertTrue(got[1, 4, 4])                           # x 2.25, y 2.25 from below: 7.75 from above
        self.assertFalse(got[1, 8, 11])                         # in the hole: x 4.25, 4.25 from above
        self.assertEqual((int(via.sum()), int(via[18, 17])), (1, 1))


@unittest.skipIf(np is None or sys.platform != "darwin", "needs numpy and a Mac")
class SolverTests(unittest.TestCase):
    def test_heat_through_layers(self):
        from tools.thermal.checks import layers
        r = layers()
        self.assertAlmostEqual(r["got"] / r["expected"], 1, delta=r["tolerance_rel"])

    def test_heat_balance_closes(self):
        from tools.thermal.grid import Model, lines
        m = Model(*[lines([0, 10, 20, 30], lambda v: 5.0)] * 3, room=20, sides_open=("-x", "+x", "-y", "+y", "+z"))
        m.fill(m.where(0, 30, 0, 30, 0, 5), 0.2, fixed=20)
        part = m.where(10, 20, 10, 20, 5, 20)
        m.fill(part, 50.0)
        m.heat(part, 0.05)
        m.run(15, 2)
        self.assertGreater(m.T.max(), 21)
        self.assertLess(abs(m.balance["rest"]), 0.05 * 0.05)


if __name__ == "__main__":
    unittest.main()
