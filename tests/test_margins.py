"""tools.margins and tools.thermal.picture: what the report shows of heat and radio noise."""
import base64
import math
from pathlib import Path
import re
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zlib

from tools import margins

try:
    import numpy as np
except ImportError:
    np = None


class MarginTests(unittest.TestCase):
    def test_room(self):
        row = lambda limit, **values: dict(name="x", limit=limit, values=values)  # noqa: E731
        self.assertEqual(margins.room(row(125, a=[100, 112], b=120)), 5)
        self.assertEqual(margins.room(row(0, a=-3, b=7)), -7)
        self.assertIsNone(margins.room(row(None, a=1)))

    def test_wrong_input_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            for unit, rows, want in (("K", {"U1": (1, {"a": 1})}, "unit"), ("dB", {}, "no values"), ("dB", {"U1": (1, {})}, "without values"), ("dB", {"": (1, {"a": 1})}, "without a name"), ("dB", {"U1": ("1", {"a": 1})}, "limit"),
                                     ("dB", {"U1": (1, {"a": "warm"})}, "no number"), ("dB", {"U1": (1, {"a": math.nan})}, "no number"), ("dB", {"U1": (1, {"a": [1, 2, 3]})}, "no pair")):
                with self.subTest(want=want), self.assertRaisesRegex(ValueError, want):
                    margins.write(Path(temp) / "x.json", unit, rows, solver="x")
            with self.assertRaisesRegex(ValueError, "for which case"):                               # nobody may leave that open
                margins.write(Path(temp) / "x.json", "°C", {"U1": (1, {"a": 1})}, solver="x")
            with self.assertRaisesRegex(ValueError, "what calculated"):
                margins.write(Path(temp) / "x.json", "dB", {"U1": (1, {"a": 1})})
            self.assertFalse((Path(temp) / "x.json").exists())
        self.assertTrue(margins.faults({"type": "other"}))
        self.assertTrue(margins.faults([1]))


@unittest.skipIf(np is None, "needs numpy")
class PictureTests(unittest.TestCase):
    def draw(self, folder, t, parts, **more):
        from tools.thermal.picture import board
        file = board(Path(folder) / "x.svg", t, np.linspace(0, 60, t.shape[0] + 1), np.linspace(0, 40, t.shape[1] + 1), parts, "Hot <case>", **more)
        text = file.read_text(encoding="utf-8")
        ET.fromstring(text)                                                                          # is it an SVG at all?
        data = base64.b64decode(re.search(r"base64,([^\"]+)", text)[1])
        w, h = struct.unpack(">II", data[16:24])
        raw = np.frombuffer(zlib.decompress(data[data.index(b"IDAT") + 4:-16]), np.uint8).reshape(h, 1 + 3 * w)[:, 1:].reshape(h, w, 3)
        return text, raw.astype(int).sum(axis=2)                                                     # small: dark, which is hot

    def test_the_hot_corner_is_where_it_belongs(self):
        t = np.full((30, 20), 50.0)
        t[25:, 17:] = 100                                                                            # right, and up
        with tempfile.TemporaryDirectory() as temp:
            text, light = self.draw(temp, t, {"U1": (57, 38), "R1": (5, 5, 71)})
        row, column = np.unravel_index(light.argmin(), light.shape)
        self.assertLess(row, light.shape[0] * .2)
        self.assertGreater(column, light.shape[1] * .8)
        for want in ("U1 100 °C", "R1 50 °C, chip 71 °C", "Hot &lt;case&gt;", "calculated, not measured", "Hottest place 100 °C", "60 × 40 mm"):
            self.assertIn(want, text)

    def test_hotter_is_always_darker(self):
        from tools.thermal.picture import colors
        light = colors(np.linspace(0, 1, 200)) @ np.array([.2126, .7152, .0722])
        self.assertTrue((np.diff(light) <= 1e-9 + 1).all() and light[0] > 2.5 * light[-1])
        self.assertTrue((np.diff(light[::10]) < 0).all())

    def test_one_temperature_and_a_common_scale(self):
        with tempfile.TemporaryDirectory() as temp:
            self.draw(temp, np.full((3, 3), 23.0), {})
            a = self.draw(temp, np.full((3, 3), 60.0), {}, scale=(50, 100))[1]
            b = self.draw(temp, np.full((3, 3), 90.0), {}, scale=(50, 100))[1]
        self.assertGreater(a.mean(), b.mean())

    def test_labels_do_not_cover_each_other(self):
        from tools.thermal.picture import places
        points, sizes = [(200 + 9 * n, 200) for n in range(12)], [(90, 20)] * 12
        got = places(points, sizes, 860, 600)
        for i, (x, y) in enumerate(got):
            for u, v in got[:i]:
                self.assertTrue(abs(x - u) >= 90 or abs(y - v) >= 20)

    def test_wrong_input_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "not on the board"):
                self.draw(temp, np.ones((3, 3)), {"U1": (61, 1)})
            with self.assertRaisesRegex(ValueError, "missing"):
                self.draw(temp, np.full((3, 3), np.nan), {})


if __name__ == "__main__":
    unittest.main()
