import tempfile
import unittest
from pathlib import Path

from tools.pcb.decoupling import check

BOARD = """(kicad_pcb (version 20240108) (generator "test")
  (net 0 "") (net 1 "VCC") (net 2 "GND")
  (footprint "U" (layer "F.Cu") (at 0 0)
    (property "Reference" "U1")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask") (net 1 "VCC"))
    (pad "2" smd rect (at 0 2) (size 1 1) (layers "F.Cu" "F.Mask") (net 2 "GND")))
  (footprint "C" (layer "F.Cu") (at 3 0)
    (property "Reference" "C1")
    (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask") (net 1 "VCC"))
    (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask") (net 2 "GND")))
  {copper}
)
"""
NETLIST = """<export><nets>
  <net code="1" name="VCC"><node ref="U1" pin="1" pintype="power_in"/><node ref="C1" pin="1" pintype="passive"/></net>
  <net code="2" name="GND"><node ref="U1" pin="2" pintype="power_in"/><node ref="C1" pin="2" pintype="passive"/></net>
</nets></export>"""
DIRECT = '(segment (start 0 0) (end 3 0) (width 0.3) (layer "F.Cu") (net 1))'
VIA_DETOUR = ('(segment (start 0 0) (end 0 -1) (width 0.3) (layer "F.Cu") (net 1)) (via (at 0 -1) (size 0.6) (drill 0.3) '
              '(layers "F.Cu" "B.Cu") (net 1)) (segment (start 0 -1) (end 1.5 -6) (width 0.3) (layer "In2.Cu") (net 1)) '
              '(segment (start 1.5 -6) (end 3 -1) (width 0.3) (layer "In2.Cu") (net 1)) (via (at 3 -1) (size 0.6) '
              '(drill 0.3) (layers "F.Cu" "B.Cu") (net 1)) (segment (start 3 -1) (end 3 0) (width 0.3) (layer "F.Cu") (net 1))')
T_JUNCTION = ('(segment (start 0 0) (end 5 0) (width 0.3) (layer "F.Cu") (net 1)) '
              '(segment (start 3 0) (end 3 0.4) (width 0.3) (layer "F.Cu") (net 1))')


class DecouplingTests(unittest.TestCase):
    def run_check(self, copper, spec=None, board=BOARD, netlist=NETLIST):
        with tempfile.TemporaryDirectory() as d:
            b, n = Path(d) / "b.kicad_pcb", Path(d) / "n.xml"
            b.write_text(board.replace("{copper}", copper), encoding="utf-8")
            n.write_text(netlist, encoding="utf-8")
            return check(b, n, spec)

    def test_direct_track_passes(self):
        r = self.run_check(DIRECT)
        self.assertTrue(r["passed"], r["problems"])
        row = r["pins"][0]
        self.assertEqual(row["meant"]["vias"], 0)
        self.assertAlmostEqual(row["meant"]["copper_mm"], 3.0)

    def test_via_detour_fails(self):
        r = self.run_check(VIA_DETOUR)
        self.assertFalse(r["passed"])
        row = r["pins"][0]
        self.assertEqual(row["meant"]["vias"], 2)
        self.assertIn("detour", row["why"])

    def test_via_free_path_preferred_over_shorter_via_path(self):
        longer_direct = ('(segment (start 0 0) (end 0 1.2) (width 0.3) (layer "F.Cu") (net 1)) '
                         '(segment (start 0 1.2) (end 3 1.2) (width 0.3) (layer "F.Cu") (net 1)) '
                         '(segment (start 3 1.2) (end 3 0) (width 0.3) (layer "F.Cu") (net 1)) '
                         '(via (at 0.2 -0.4) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1)) '
                         '(segment (start 0 0) (end 0.2 -0.4) (width 0.3) (layer "F.Cu") (net 1)) '
                         '(segment (start 0.2 -0.4) (end 2.8 -0.4) (width 0.3) (layer "B.Cu") (net 1)) '
                         '(via (at 2.8 -0.4) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1)) '
                         '(segment (start 2.8 -0.4) (end 3 0) (width 0.3) (layer "F.Cu") (net 1))')
        r = self.run_check(longer_direct)
        self.assertEqual(r["pins"][0]["meant"]["vias"], 0)
        self.assertAlmostEqual(r["pins"][0]["meant"]["copper_mm"], 5.4)
        self.assertTrue(r["passed"], r["problems"])

    def test_no_track_path_fails(self):
        r = self.run_check("")
        self.assertIn("no track path", r["pins"][0]["why"])

    def test_t_junction_is_followed(self):
        r = self.run_check(T_JUNCTION)
        self.assertTrue(r["passed"], r["problems"])

    def test_connector_is_not_a_capacitor(self):
        r = self.run_check(DIRECT, board=BOARD.replace('"C1"', '"CN1"'), netlist=NETLIST.replace('"C1"', '"CN1"'))
        self.assertFalse(r["passed"])
        self.assertIn("no capacitor on the net", r["problems"][0])

    def test_nothing_checked_is_not_a_pass(self):
        r = self.run_check(DIRECT, netlist=NETLIST.replace("power_in", "passive"))
        self.assertFalse(r["passed"])
        self.assertIn("nothing was checked", r["problems"][0])

    def test_inner_layers_of_a_six_layer_board_are_followed(self):
        r = self.run_check(VIA_DETOUR.replace("In2.Cu", "In3.Cu"))
        self.assertEqual(r["pins"][0]["meant"]["vias"], 2)

    def test_net_names_as_kicad_10_writes_them(self):
        def names(text):
            return text.replace('(net 1 "VCC")', '(net "VCC")').replace('(net 2 "GND")', '(net "GND")').replace("(net 1)", '(net "VCC")')
        self.assertTrue(self.run_check(names(DIRECT), board=names(BOARD))["passed"])

    def test_acceptance_needs_reason_and_is_reported(self):
        spec = {"decoupling_check": {"pins": {"U1.1": {"accept": True, "reason": "test"}}}}
        r = self.run_check(VIA_DETOUR, spec)
        self.assertTrue(r["passed"])
        self.assertEqual(r["pins"][0]["status"], "accepted")
        with self.assertRaises(ValueError):
            self.run_check(VIA_DETOUR, {"decoupling_check": {"pins": {"U1.1": {"accept": True}}}})


if __name__ == "__main__":
    unittest.main()
