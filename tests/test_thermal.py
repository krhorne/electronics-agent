import json
import struct
import sys
import tempfile
import types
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


@unittest.skipIf(np is None, "needs numpy")
class GridTests(unittest.TestCase):
    def test_the_boxes_start_small_at_the_outer_walls(self):
        from tools.thermal.grid import WALL, lines
        e = lines([0, 2, 58, 60], lambda v: 3.0, grow=(-40, 160), walls=(0, 60))
        d = np.diff(e)
        for wall in (0, 2, 58, 60):
            self.assertLess(abs(e - wall).min(), 1e-9)
        self.assertLessEqual(max(d[np.searchsorted(e, -1e-6) - 1], d[np.searchsorted(e, 60 - 1e-6)]), WALL + 1e-9)
        self.assertLessEqual(max(d[(e[:-1] >= 0) & (e[1:] <= 60)]), 3 + 1e-9)
        self.assertTrue((d > 0).all())
        self.assertEqual((e[0], e[-1]), (-40, 160))
        self.assertEqual(lines([0, 3], lambda v: 1.0).tolist(), [0, 1, 2, 3])                              # without walls nothing has changed
        with self.assertRaises(AssertionError):
            lines([0, 3], lambda v: 1.0, walls=(2,))

    def test_the_width_at_the_outer_walls_is_found(self):
        from tools.thermal.grid import Model, lines
        def box(walls, hollow=True, table=False):
            e = lines([0, 2, 58, 60], lambda v: 3.0, grow=(-40, 160), walls=walls)
            z = lines([-6, 0, 2, 58, 60], lambda v: 3.0, grow=(160,), walls=walls)
            m = Model(e, e, z, sides_open=("-x", "+x", "-y", "+y", "+z"))
            m.fill(m.where(0, 60, 0, 60, 0, 60), 160)
            if hollow:
                m.type[m.where(2, 58, 2, 58, 2, 58)] = 0
            if table:
                m.fill(m.where(-40, 160, -40, 160, -6, 0), .2)
            return m
        coarse, fine = box(()).outside(), box((0, 60)).outside()
        self.assertGreater(coarse[0], 1.5)
        self.assertLessEqual(fine[1], 1 + 1e-9)
        self.assertEqual(fine, box((0, 60), hollow=False).outside())                                      # the air inside does not count
        self.assertLessEqual(box((0, 60), table=True).outside()[1], 1 + 1e-9)                             # nor does the table
        self.assertIsNone(Model([0, 1], [0, 1], [0, 1]).outside())
        for apart, want in ((8, 2), (16, 4)):                                                             # two plates with boxes of 4 mm between them, 2 outside: a narrow gap does not count
            e = np.concatenate([np.arange(-20, 1, 2.0), np.arange(4, apart + 1, 4.0), np.arange(apart + 2, 50, 2.0)])
            m = Model(e, [0, 1], np.arange(0, 41, 2.0), sides_open=("-x", "+x", "+z"))
            m.fill(m.where(-2, 0, 0, 1, 0, 20), 160)
            m.fill(m.where(apart, apart + 2, 0, 1, 0, 20), 160)
            self.assertEqual(m.outside()[1], want)


def settled(slots=True):
    """A box with a warm part in it and air that moves to the right at 50 mm/s, made up instead of calculated. The table lies below."""
    e = [np.arange(-30, 71, 2.0), np.arange(-30, 61, 2.0), np.arange(-4, 61, 2.0)]
    shape = tuple(len(v) - 1 for v in e)
    x, y, z = np.meshgrid(*[(v[1:] + v[:-1]) / 2 for v in e], indexing="ij")
    name = np.full(shape, "", dtype=object)
    name[z < 0] = "table"
    outer, inner = (x > 0) & (x < 40) & (y > 0) & (y < 30) & (z > 0) & (z < 20), (x > 2) & (x < 38) & (y > 2) & (y < 28) & (z > 2) & (z < 18)
    name[outer & ~inner & ~(slots & (y > 10) & (y < 20) & (z > 8) & (z < 14))] = "case"
    name[(x > 16) & (x < 24) & (y > 4) & (y < 10) & (z > 2) & (z < 6)] = "U1"
    kind = (name != "").astype(np.uint8)
    u = np.zeros((3, *shape))
    u[0][kind == 0] = .05
    return types.SimpleNamespace(e=e, T=np.where(name == "U1", 80.0, 25 + .2 * (x + 30)), u=u, type=kind, name=name, room=25.0)


@unittest.skipIf(np is None, "needs numpy")
class ViewTests(unittest.TestCase):
    parts = {"Regulator </script><b>": (81.04, 125, "U1"), "Air": (40, None)}

    def test_the_page_holds_the_temperatures_of_the_model(self):
        from tools import report_html
        from tools.thermal import view
        import base64
        import zlib
        m = settled()
        with tempfile.TemporaryDirectory() as d:
            page = view.write(Path(d) / "view", "Board <r1>", [view.scene("Warm", m, self.parts, "A note", shell=("case",)), view.scene("No case", m, {"U1": (80, 75, "U1")})])
            text = (page.parent / "data.js").read_text(encoding="utf-8")
            self.assertNotIn("</script", text)
            data = json.loads(text[len("const DATA="):-2])
            for s, whole in zip(data["scenes"], (True, False)):
                shape = [len(v) - 1 for v in s["edges"]]
                back = lambda k: np.cumsum(np.frombuffer(zlib.decompress(base64.b64decode(s[k])), np.uint8).reshape(shape), axis=-1, dtype=np.uint8)  # noqa: E731, B023
                at = [int(np.searchsorted(m.e[a], s["edges"][a][0] + 1e-6) - 1) for a in range(3)]
                cut = tuple(slice(a, a + n) for a, n in zip(at, shape))
                self.assertLess(abs(back("T") * data["step"] + data["lo"] - m.T[cut]).max(), data["step"])
                self.assertEqual([data["names"][i] for i in back("ids").ravel()], m.name[cut].ravel().tolist())
                self.assertEqual(s["hull"], [[0, 40], [0, 30], [0, 20]] if whole else None)
            self.assertEqual(data["scenes"][0]["parts"], [dict(name="Regulator </script><b>", value=81.0, limit=125, at=[20, 7, 6]), dict(name="Air", value=40, limit=None, at=None)])
            self.assertEqual((data["range"], data["scenes"][0]["fastest"]), ([25, 80], .05))
            html = page.read_text(encoding="utf-8")
            self.assertNotRegex(html, r"https?:|<link")                                                  # nothing is loaded from outside
            (title, inside), = report_html.views("[3D](view/index.html)", Path(d))
            self.assertIn("const DATA=", inside)
            self.assertNotIn("src=", inside)

    def test_the_air_is_followed_through_the_openings(self):
        from tools.thermal import view
        m = settled()
        ways = view.scene("Warm", m, self.parts, shell=("case",))["paths"]
        through = [w for w in ways if w[:, 0].min() < 0 and w[:, 0].max() > 40 and ((w[:, 0] > 4) & (w[:, 0] < 36) & (w[:, 2] > 2) & (w[:, 2] < 18)).any() and (abs(w[:, 1] - 15) < 13).all()]
        self.assertTrue(through)
        for w in through:
            wall = ((w[:, 0] > 0) & (w[:, 0] < 2)) | ((w[:, 0] > 38) & (w[:, 0] < 40))
            self.assertTrue(((w[wall, 1] > 10) & (w[wall, 1] < 20) & (w[wall, 2] > 8) & (w[wall, 2] < 14)).all())
            self.assertAlmostEqual((w[-1, 0] - w[0, 0]) / (w[-1, 4] - w[0, 4]), 50, delta=15)            # mm/s, a little slower beside the walls
        shut = view.scene("Closed", settled(False), self.parts, shell=("case",))["paths"]
        for w in shut:
            inside = (w[:, 0] > 0) & (w[:, 0] < 40) & (w[:, 1] > 0) & (w[:, 1] < 30) & (w[:, 2] < 20)
            self.assertIn(inside.mean(), (0, 1))                                                        # no path through a wall
        m.u[:] = 0
        self.assertEqual(view.scene("Still", m, self.parts)["paths"], [])

    def test_what_is_wrong_is_refused(self):
        from tools.thermal import view
        from tools.thermal.grid import Model
        lost, bare, uneven = settled(), settled(), settled()
        lost.T[3, 3, 3], bare.type = np.nan, bare.type * (bare.name == "table")
        uneven.T = uneven.T[1:]
        for m, parts, more, words in ((Model(*[np.arange(0, 5.0)] * 3), self.parts, {}, "run the model first"), (lost, self.parts, {}, "missing"), (uneven, self.parts, {}, "sizes"), (bare, {"Air": (30, None)}, {}, "nothing in the model but"),
                                      (settled(), {"U2": (50, 60, "U2")}, {}, "nothing in the model is called U2"), (settled(), self.parts, dict(shell=("box",)), "called box"), (settled(), {}, {}, "at least one part")):
            with self.assertRaisesRegex(ValueError, words):
                view.scene("x", m, parts, **more)
        with self.assertRaisesRegex(ValueError, "no situation"):
            view.write("nowhere", "x", [])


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
        with self.assertWarnsRegex(UserWarning, "outer walls is 5.0 mm wide"):                            # coarse on purpose
            m.run(15, 2)
        self.assertGreater(m.T.max(), 21)
        self.assertLess(abs(m.balance["rest"]), 0.05 * 0.05)


if __name__ == "__main__":
    unittest.main()
