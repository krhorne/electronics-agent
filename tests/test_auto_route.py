"""tools.routing.auto: Freerouting first, our own router after it, and what counts as passing. The last tests need KiCad."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from tests.small_board import make
from tools.routing import auto

RULES = {"planes": ["In1.Cu"], "layers": {"Analog": ["F.Cu"]}, "apart": [["Digital", "Analog", 0.5]]}
DSN = """(pcb x
  (structure
    (layer F.Cu
      (type signal)
    )
    (layer In1.Cu
      (type signal)
    )
    (layer B.Cu
      (type signal)
    )
  )
  (network
    (class Analog /A
      (circuit
        (use_via V)
      )
    )
    (class Digital /D
      (circuit
        (use_via V)
      )
    )
  )
  (wiring
  )
)
"""


def finding(kind, x=1):
    return {"type": kind, "description": kind, "items": [{"description": "Track", "pos": {"x": x, "y": 1}}]}


def report(*kinds, open_=0, parity=()):
    return {"violations": [finding(k) for k in kinds], "schematic_parity": [finding(k) for k in parity], "unconnected_items": [{}] * open_}


class Rules(unittest.TestCase):
    def test_layers_and_distances_go_into_the_export(self):
        text = auto.with_rules(DSN, RULES)
        analog, digital = text.split("(class Analog")[1].split("(class Digital")[0], text.split("(class Digital")[1]
        self.assertIn("(use_layer F.Cu)", analog)
        self.assertIn("(use_layer F.Cu B.Cu)", digital)                        # never the ground layer
        self.assertRegex(text, r"\(classes Digital Analog\)\s+\(rule\s+\(clearance 500\)")
        self.assertEqual(text.count("("), text.count(")"))

    def test_an_export_or_rule_that_does_not_fit_is_refused(self):
        for text, rules in ((DSN, {**RULES, "planes": ["In9.Cu"]}), (DSN, {**RULES, "layers": {"Analog": ["In1.Cu"]}}), (DSN.replace("(wiring", "(other"), RULES)):
            with self.assertRaises(ValueError):
                auto.with_rules(text, rules)


class Verdict(unittest.TestCase):
    def test_only_a_clean_board_passes(self):
        self.assertEqual(auto.verdict(report(), report(), 0, None), [])
        self.assertEqual(auto.verdict(report(), report(), 0, 0), [])
        for case in ((report(open_=1), 0, None), (report("clearance"), 0, None), (report(parity=("net_conflict",)), 0, None), (report(), 1, None), (report(), 0, 1)):
            self.assertTrue(auto.verdict(report(), *case))

    def test_a_finding_of_the_start_board_is_not_the_routers(self):
        self.assertEqual(auto.verdict(report("library"), report("library"), 0, None), [])
        self.assertTrue(auto.verdict(report("clearance"), report("clearance", "clearance"), 0, None))          # a second one is

    def test_without_a_pass_the_most_complete_board_is_kept(self):
        a, b = dict(board="a", open=3, findings=0, lacks=["x"]), dict(board="b", open=0, findings=9, lacks=["x"])
        self.assertIs(auto.choose([a, b]), b)
        self.assertIs(auto.choose([a, b, c := dict(board="c", open=0, findings=0, lacks=[])]), c)
        self.assertIsNone(auto.choose([dict(board=None, lacks=["did not finish"])]))


class Order(unittest.TestCase):
    """The routers are replaced by ones that write down that they ran; `good` names those whose board passes."""

    def run_with(self, good, installed=True):
        ran = []

        def stub(name):
            def route(self_, start, board, what="all", stitch=True):
                name_ = "ground" if what == "ground" else board.parent.name
                if what != "ground":
                    ran.append(name_)
                shutil.copy2(start, board)
                return 1, 1
            return route

        def drc(self_, board):
            return report(open_=0 if board.parent.name in (*good, "start") else 2)

        with tempfile.TemporaryDirectory() as t, mock.patch.object(auto, "KiCad"), mock.patch.object(auto.host, "require"), mock.patch.object(auto.host, "python"), \
                mock.patch.object(auto, "freerouting", lambda: ["x"] if installed else None), mock.patch.object(auto.Route, "drc", drc), \
                mock.patch.object(auto.Route, "own", stub("own")), mock.patch.object(auto.Route, "freerouting", stub("freerouting")), mock.patch("builtins.print"):
            board = Path(t) / "in/b.kicad_pcb"
            board.parent.mkdir()
            board.write_text("(kicad_pcb\n" + "".join(f'\t\t({i} "{l}" signal)\n' for i, l in enumerate(("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))) + ")")
            code = auto.main([str(board), str(Path(t) / "out")])
            made = json.loads((Path(t) / "out/report.json").read_text())
            self.assertTrue((Path(t) / "out/routed/b.kicad_pcb").is_file())
            self.assertEqual(auto.main([str(board), str(Path(t) / "out")]), 2)     # never over an earlier result
        return code, ran, made

    def test_freerouting_is_first_and_enough_when_it_passes(self):
        code, ran, made = self.run_with(["freerouting", "own"])
        self.assertEqual((code, ran, made["router"], made["passed"]), (0, ["freerouting"], "freerouting", True))

    def test_our_router_follows_when_freerouting_does_not_pass(self):
        code, ran, made = self.run_with(["own"])
        self.assertEqual((code, ran, made["router"]), (0, ["freerouting", "own"], "own"))
        self.assertEqual(made["attempts"][0]["lacks"], ["2 open connections"])

    def test_our_router_alone_when_freerouting_is_not_installed(self):
        code, ran, made = self.run_with(["own"], installed=False)
        self.assertEqual((code, ran), (0, ["own"]))
        self.assertIn("not installed", made["attempts"][0]["lacks"][0])

    def test_nothing_passes(self):
        code, _, made = self.run_with([])
        self.assertEqual((code, made["passed"]), (1, False))


@unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1" and (shutil.which("clang++") or shutil.which("g++")), "real KiCad and a compiler")
class Real(unittest.TestCase):
    """The small test board with only its supply trace drawn; the routers do the rest."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.t = Path(cls.temp.name)
        cls.board = make(cls.t)
        (cls.t / "rules.json").write_text(json.dumps(RULES))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def route(self, name):
        before = self.board.read_bytes()
        code = auto.main([str(self.board), str(self.t / name), "--rules", str(self.t / "rules.json")])
        self.assertEqual(self.board.read_bytes(), before)
        made = json.loads((self.t / name / "report.json").read_text())
        self.assertEqual(code, 0, made["attempts"])
        self.assertRegex(made["ground_vias"], r"^(\d+) of \1 set")
        final = json.loads((self.t / name / "routed/drc.json").read_text())
        self.assertEqual(final["unconnected_items"], [])
        return made

    @unittest.skipUnless(auto.freerouting(), "Freerouting is not installed")
    def test_freerouting(self):
        self.assertEqual(self.route("free")["router"], "freerouting")

    def test_our_router_after_a_failure_of_freerouting(self):
        with mock.patch.object(auto.Route, "freerouting", side_effect=RuntimeError("stopped")), mock.patch.object(auto, "freerouting", lambda: ["x"]):
            made = self.route("own")
        self.assertEqual([a["router"] for a in made["attempts"]], ["freerouting", "own"])
        self.assertEqual(made["attempts"][0]["lacks"], ["did not finish: stopped"])


if __name__ == "__main__":
    unittest.main()
