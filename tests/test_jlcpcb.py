"""JLCPCB's order files: parts data from kept answers, rotations, reading of values and Gerbers. With KICAD_INTEGRATION=1 also a whole order, for the
small test board. The parts, their numbers and the two services' answers are invented for these tests: nothing here can be ordered."""
import csv
import json
import os
from pathlib import Path
import tempfile
import unittest

from tests.small_board import make
from tools.pcb import jlcpcb, jlcpcb_check

DATA = Path(__file__).resolve().parent / "data/jlcpcb"
CHIP = {str(i): (round(-1.905 + 1.27 * (i - 1 if i < 5 else 8 - i), 3), -2.475 if i < 5 else 2.475) for i in range(1, 9)}      # drawn a quarter turn from KiCad's way
TWO = {"1": (-.95, 0), "2": (.95, 0)}
# number: part number, description, package, pads with y up, names of the pins
STOCK = {
    "C9000001": ("TEST-NE555D", "NE555 timer SOIC-8", "SOIC-8", CHIP, dict(zip("12345678", ("GND", "TRIG", "OUT", "RESET", "CONT", "THRES", "DISCH", "VCC")))),
    "C9000002": ("TEST-R-10K", "125mW 10kΩ ±1% Thick Film 0805", "R0805", TWO, None),
    "C9000003": ("TEST-R-49K9", "125mW 49.9kΩ ±1% Thick Film 0805", "R0805", TWO, None),
    "C9000004": ("TEST-R-1K", "125mW 1kΩ ±1% Thick Film 0805", "R0805", TWO, None),
    "C9000005": ("TEST-C-10U", "10uF 25V X5R ±10% 0805", "C0805", TWO, None),
    "C9000006": ("TEST-C-10N", "10nF 50V X7R ±10% 0805", "C0805", TWO, None),
    "C9000007": ("TEST-C-100N", "100nF 50V X7R ±10% 0805", "C0805", TWO, None),
    "C9000008": ("TEST-KT-0805R", "Red LED 0805", "LED0805", TWO, {"1": "K", "2": "A"}),
}


def answers(url):
    """What the two public services would say, in their form, for the invented parts."""
    if "easyeda" not in url:
        return {"components": [dict(lcsc=int(c[1:]), mfr=mfr, description=text, stock=1000, price=.01, is_basic=text.startswith("125mW"), is_preferred=False) for c, (mfr, text, *_) in STOCK.items()]}
    mfr, _, body, pads, names = STOCK[url.split("/products/")[1].split("/")[0]]
    shape = [f"PAD~RECT~{4000 + x / .254}~{3000 - y / .254}~4~4~1~~{k}~0" for k, (x, y) in pads.items()]
    pins = [f"P~show~0~{k}~0~0^^0~0^^M^^1~0~0~0~{(names or {}).get(k, k)}~start" for k in pads]
    return {"result": {"title": mfr, "dataStr": {"shape": pins}, "packageDetail": {"title": body, "dataStr": {"head": {"x": 4000, "y": 3000}, "shape": shape}}}}


class PartsTests(unittest.TestCase):
    def test_library_from_the_kept_answers(self):
        with tempfile.TemporaryDirectory() as t:
            got = jlcpcb.library(DATA / "parts.csv", Path(t) / "l.json", answers)
        self.assertEqual(sorted(got), sorted(STOCK))
        for code, (mfr, text, body, pads, names) in STOCK.items():
            p = got[code]
            self.assertEqual((p["part"], p["description"], p["package"], p["basic"]), (mfr, text, body, text.startswith("125mW")))
            for k, x, y in p["pads_y_up_mm"]:
                self.assertAlmostEqual(x, pads[k][0], places=2)
                self.assertAlmostEqual(y, pads[k][1], places=2)
            self.assertEqual(p["pin_names"], names or {k: k for k in pads})

    def test_a_wrong_row_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            table = Path(t) / "p.csv"
            for row in ("10uF,C9000005,Test,TEST-C-10U,10uF|50V", "10uF,C9000006,Test,TEST-C-10U,"):       # another voltage; another part's number
                table.write_text("Value,JLCPCB,Manufacturer,Part number,Must say\n" + row + "\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    jlcpcb.library(table, Path(t) / "l.json", answers)
                self.assertFalse((Path(t) / "l.json").exists())

    def test_a_part_that_jlcpcb_does_not_stock(self):
        head = "Schematic part,JLCPCB,Manufacturer,Part number,Must say,Drawing\n"
        with tempfile.TemporaryDirectory() as t:
            table = Path(t) / "p.csv"
            table.write_text(head + "OLD-1,,Test,NEW-1,10uF|50V|X7R,C9000005\n", encoding="utf-8")
            got = jlcpcb.library(table, Path(t) / "l.json", answers)
            self.assertEqual((list(got), got["NEW-1"]["stock"], got["NEW-1"]["description"]), (["NEW-1"], 0, "10uF 50V X7R"))
            self.assertEqual([q[0] for q in got["NEW-1"]["pads_y_up_mm"]], ["1", "2"])
            for row in ("OLD-1,,Test,NEW-1,,C9000005", "OLD-1,C9000005,Test,NEW-1,10uF,C9000005"):       # no values; another part than its own drawing says
                table.write_text(head + row + "\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    jlcpcb.library(table, Path(t) / "l2.json", answers)

    def test_a_drawing_is_asked_for_only_once(self):
        asked = []
        with tempfile.TemporaryDirectory() as t:
            get = jlcpcb.kept(Path(t) / "easyeda", lambda url: asked.append(url) or {"result": 1}, pause=0)
            for _ in range(2):
                get("https://easyeda.com/api/products/C1/components?version=6")
                get("https://jlcsearch.tscircuit.com/api/search?q=x")
        self.assertEqual([("easyeda" in u) for u in asked], [True, False, False])

    def test_the_exact_part_comes_first(self):
        index = {"components": [{"mfr": "BZT52C12S"}, {"mfr": "BZT52C12"}, {"mfr": "BZT52C12-7-F"}]}           # the index had it at place 57
        self.assertEqual([c["mfr"] for c in jlcpcb.search("BZT52C12-7-F", get=lambda url: index)], ["BZT52C12-7-F", "BZT52C12S", "BZT52C12"])


class ReplacementTests(unittest.TestCase):
    def test_worse_parts_are_named(self):
        part = lambda text: {"description": text}  # noqa: E731
        good = "8.2nF 50V NP0 ±1% 0805"
        self.assertEqual(jlcpcb_check.worse("C0805C822F5GACTU", "0805 C0G 50 V", "8.2n", part(good)), [])
        for text, what in ((good.replace("±1%", "±5%"), "percent"), (good.replace("50V", "25V"), "volt"), (good.replace("NP0", "X7R"), "kind"), (good.replace("±1%", ""), "percent")):
            bad = jlcpcb_check.worse("C0805C822F5GACTU", "0805 C0G 50 V", "8.2n", part(text))
            self.assertEqual([b.split()[0] for b in bad], [what], text)
        self.assertEqual(jlcpcb_check.worse("TNPW08053K57BEEA", "0.1 %, 25 ppm/K, E24/E192", "3.57k", part("3.57kΩ Thin Film ±0.1% ±25ppm/℃ 0805")), [])
        self.assertTrue(jlcpcb_check.worse("TNPW08053K57BEEA", "0.1 %, 25 ppm/K, E24/E192", "3.57k", part("3.57kΩ Thick Film ±1% ±100ppm/℃ 0805")))
        self.assertEqual(jlcpcb_check.worse("C0805C221J5GACTU", "0805 C0G 50 V", "220p", part("220pF 50V C0G ±5% 0805")), [])

    def test_size_and_power_are_compared(self):
        part = lambda text: {"description": text}  # noqa: E731
        good, note = "-55℃~+155℃ 1W 330Ω 500V Thick Film Resistor ±1% ±100ppm/℃ 2512", "1 %, 100 ppm/K, 1 W at 70 C"
        for text, what in ((good, []), (good.replace("1W", "2W"), []), (good.replace("1W", "500mW"), ["watt"]), (good.replace("1W ", ""), ["watt"]), (good.replace("2512", "1206"), ["size"]), (good.replace("1W", "250mW").replace("2512", "1206"), ["watt", "size"])):
            self.assertEqual([b.split()[0] for b in jlcpcb_check.worse("CRCW2512330RFKEG", note, "330 1W", part(text), "R_2512_6332Metric")], what, text)
        self.assertEqual(jlcpcb_check.worse("CRCW12062K70FKEA", "1 %, 0.25 W, 1206; at most 0.10 W here", "2.7k", part("2.7kΩ 200V 250mW ±1% ±100ppm/℃ 1206"), "R_1206_3216Metric"), [])
        self.assertEqual([b.split()[0] for b in jlcpcb_check.worse("C0805C822F5GACTU", "0805 C0G 50 V", "8.2n", part("8.2nF 50V C0G ±1% 0603"))], ["size"])

    def test_solder_paste_in_several_windows(self):
        pad = ("U1", "9", 10, 20, "GND", 2, 1, 90)                       # 4 x 2 mm, turned by 90 degrees
        self.assertTrue(jlcpcb_check.inside((10.9, 21.9, None), pad))
        self.assertFalse(jlcpcb_check.inside((11.9, 20.9, None), pad))


class GeometryTests(unittest.TestCase):
    def test_rotation_is_found_from_the_pads(self):
        theirs = {"1": (-1, -2), "2": (1, -2), "3": (0, 2)}
        for turn, (c, s) in {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}.items():
            ours = {k: (10 + c * x - s * y, 20 + s * x + c * y) for k, (x, y) in theirs.items()}
            got, mid, off, other = jlcpcb.place(ours, theirs)
            self.assertEqual((got, round(mid[0], 6), round(mid[1], 6), round(off, 6)), (turn, 10, 20, 0))
            self.assertGreater(other, 1)

    def test_paste_is_taken_from_the_named_parts_only(self):
        part = '\n\t(footprint "x"\n\t\t(property "Reference" "%s")\n\t\t(pad "1" smd rect (layers "F.Cu" "F.Mask" "F.Paste"))\n\t)'
        got = jlcpcb.without_paste("(kicad_pcb" + part % "U3" + part % "U30" + "\n)", {"U3"})
        self.assertEqual(got.count('"F.Paste"'), 1)
        self.assertIn('"F.Paste"', got[got.index("U30"):])

    def test_openings(self):
        text = "%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,1.448000*%\n%ADD11R,1.0X2.0*%\nG01*\nD10*\nX2500000Y50000000D03*\nD11*\nX1000000Y-2000000D03*\nG36*\nX0Y0D02*\nG01*\nX2000000Y0D01*\nY1000000D01*\nX0D01*\nY0D01*\nG37*\nM02*\n"
        self.assertEqual([tuple(round(v, 6) if v is not None else None for v in q) for q in jlcpcb_check.openings(text)], [(2.5, 50, 1.448), (1, -2, None), (1, .5, None)])

    def test_values(self):
        for text, want in (("4R7", 4.7), ("2n2 C0G", 2.2e-9), ("10k", 1e4), ("49R9 0.1%", 49.9), ("0.1uF", 1e-7), ("100n", 1e-7), ("2M2", 2.2e6), ("3R", 3), ("22u/25V", 2.2e-5)):
            self.assertAlmostEqual(jlcpcb_check.number(text) / want, 1, places=9, msg=text)
        self.assertAlmostEqual(jlcpcb_check.described("2.2nF 50V C0G ±5% 0805", "C"), 2.2e-9)
        self.assertAlmostEqual(jlcpcb_check.described("150V 1.65kΩ 125mW ±0.1%", "R"), 1650)
        self.assertAlmostEqual(jlcpcb_check.described("125mW 4.7Ω ±1%", "R"), 4.7)


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "real KiCad")
class WholeOrderTests(unittest.TestCase):
    def test_a_whole_order_and_its_independent_check(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            make(t)
            for name in ("small.json", "parts.csv"):
                (t / name).write_bytes((DATA / name).read_bytes())
            jlcpcb.library(t / "parts.csv", t / "library.json", answers)
            order, out = jlcpcb.Order(t / "small.json"), t / "o"
            made = jlcpcb.files(order, out)
            self.assertTrue(made["gerbers_against_board"]["passed"])
            turned = {r["Designator"]: float(r["Rotation"]) for r in csv.DictReader((out / "small-cpl.csv").open(encoding="utf-8"))}
            self.assertEqual(turned, {"U1": 270, "R1": 90, "R2": 90, "R3": 180, "C1": 270, "C2": 0, "C3": 0, "D1": 0})      # U1 stands at 0 in KiCad
            r = jlcpcb_check.run(order, out)
            self.assertEqual((r["problems"], r["planted_faults_missed"], r["placed"], r["pins_checked"], r["paste_openings"]), ([], [], 8, 22, 22))
            self.assertGreater(r["planted_faults"], 10)
            with self.assertRaises(ValueError):
                jlcpcb.files(order, out)


if __name__ == "__main__":
    unittest.main()
