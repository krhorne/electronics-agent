"""tools.schematic.protection on a small circuit written here, with one fault each."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.schematic import protection as p

ROOT = Path(__file__).resolve().parents[1]
PARTS = {  # ref: value, library, part, description
    "J1": ("POWER", "Connector_Generic", "Conn_01x02", "connector"), "J2": ("SENSOR", "Connector_Generic", "Conn_01x04", "connector"), "TP1": ("5V", "Connector", "TestPoint", "test point"),
    "F1": ("1A", "Device", "Fuse", "Fuse"), "Q1": ("P-FET", "Device", "Q_PMOS", "P-MOSFET"), "D1": ("SMBJ15A", "Device", "D_TVS", "Transient-voltage-suppression diode"),
    "D2": ("SMBJ12CA", "Device", "D_TVS", "Transient-voltage-suppression diode"), "R1": ("3.3k", "Device", "R", "Resistor"), "R2": ("33R", "Device", "R", "Resistor"), "R3": ("10k", "Device", "R", "Resistor"),
    "C1": ("10u", "Device", "C", "Capacitor"), "U1": ("AMP", "Amplifier", "AMP", "Amplifier"), "U2": ("LDO", "Regulator", "LDO", "Regulator")}
NETS = {  # net: ref.pin(.function.type)
    "PLUG_12V": "J1.1 F1.1", "FUSED": "F1.2 Q1.3.D D1.1", "VPS": "Q1.2.S C1.1 U2.1.IN.power_in", "GND": "J1.2 J2.4 D1.2 D2.2 C1.2 U1.4.GND.power_in U2.2.GND.power_in Q1.1.G",
    "+5V": "U2.3.OUT.power_out U1.5.V+.power_in R3.2 TP1.1 J2.3", "/in/SENSE": "J2.1 D2.1 R1.1", "AMP_IN": "R1.2 U1.1.IN.input R3.1", "/in/BARE": "J2.2 R2.1", "AMP_2": "R2.2 U1.2.IN.input"}
CLAMPS = {"SMBJ12CA": {"working_v": 12, "clamp_v": 19.9, "source": "test"}, "SMBJ15A": {"working_v": 15, "clamp_v": 24.4, "source": "test"}}
CHIPS = {"U1": {"max_v": 15, "max_ma": 10, "source": "test"}}


def xml(parts=PARTS, nets=NETS, dnp=()):
    comps = "".join(f'<comp ref="{r}"><value>{v}</value><libsource lib="{l}" part="{q}" description="{d}"/>{"<property name=%sdnp%s/>" % (chr(34), chr(34)) if r in dnp else ""}</comp>' for r, (v, l, q, d) in parts.items())
    node = lambda t: (lambda a: f'<node ref="{a[0]}" pin="{a[1]}" pinfunction="{a[2]}" pintype="{a[3]}"/>')((t.split(".") + ["", "passive"])[:4] if t.count(".") != 2 else t.split(".") + ["passive"])  # noqa: E731
    return f'<export><components>{comps}</components><nets>{"".join(f"""<net name="{n}">{"".join(map(node, v.split()))}</net>""" for n, v in nets.items())}</nets></export>'


class ProtectionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "netlist.xml"
        self.path.write_text(xml(), encoding="utf-8")
        self.answers = Path(self.folder.name) / "protection.json"

    def circuit(self, **kw):
        self.path.write_text(xml(**kw), encoding="utf-8")
        return p.Circuit(self.path)

    def found(self, answers, **kw):
        return {name: (level, text) for level, name, text in p.findings(self.circuit(**kw), answers)[0]}

    def run_tool(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = p.main([str(self.path), "--answers", str(self.answers), *args])
        return code, out.getvalue(), err.getvalue()

    def test_ohms(self):
        for text, ohm in (("3.3k", 3300), ("4k7", 4700), ("0R1", .1), ("49.9", 49.9), ("33R", 33), ("1M", 1e6), ("100", 100), ("0R", 0)):
            self.assertAlmostEqual(p.ohms(text), ohm)

    def test_follows_each_pin_to_the_first_chip(self):
        rows = {r["net"]: r for ref in ("J1", "J2") for r in p.table(self.circuit())[ref]}
        self.assertEqual(rows["PLUG_12V"]["chips"], [("U2.1", 0, ["F1", "Q1"])])
        self.assertEqual([(c[0], c[2]) for c in rows["PLUG_12V"]["clamps"]], [("D1", ["F1"])])
        self.assertEqual(rows["/in/SENSE"]["chips"], [("U1.1", 3300, ["R1"])])
        self.assertEqual(rows["+5V"]["out"], ["U2.3"])
        self.assertTrue(rows["GND"]["ground"])

    def test_test_points_are_no_connectors(self):
        self.assertEqual(self.circuit().connectors(), ["J1", "J2"])

    def test_bare_pins_are_named_and_a_protected_one_is_not(self):
        found = self.found({})
        self.assertIn("J2.2,3 direct", found)
        self.assertIn("BARE", found["J2.2,3 direct"][1])
        self.assertNotIn("SENSE", found["J2.2,3 direct"][1])

    def test_a_diode_that_is_not_fitted_does_not_count(self):
        self.assertEqual([r["clamps"] for r in p.table(self.circuit(dnp=("D2",)))["J2"] if r["net"] == "/in/SENSE"], [[]])

    def test_supply_without_fuse_reverse_or_surge_protection(self):
        nets = {**NETS, "PLUG_12V": "J1.1 U2.1.IN.power_in", "FUSED": "F1.2 Q1.3.D D1.1", "VPS": "Q1.2.S C1.1"}
        self.assertLessEqual({"J1.1 fuse", "J1.1 reversed", "J1.1 surge"}, set(self.found({}, nets=nets)))
        self.assertFalse({"J1.1 fuse", "J1.1 reversed", "J1.1 surge"} & set(self.found({})))

    def test_surge_diode_made_for_too_little(self):
        answers = {"connectors": {"J2": {"where": "outside", "normal_v": {"1": 13}}}, "clamps": CLAMPS, "chips": CHIPS}
        self.assertEqual(self.found(answers)["J2.1 working"][0], "FAULT")
        answers["connectors"]["J2"]["normal_v"] = {"1": 10}
        self.assertNotIn("J2.1 working", self.found(answers))

    def test_source_on_a_dead_board(self):
        answers = {"connectors": {"J2": {"where": "outside", "normal_v": {"1": 12}, "dead": True}}, "clamps": CLAMPS, "chips": CHIPS}
        self.assertNotIn("J2.1 dead", self.found(answers))                                          # 12 V / 3.3 kohm = 3.6 mA
        level, text = self.found(answers, parts={**PARTS, "R1": ("1k", *PARTS["R1"][1:])})["J2.1 dead"]  # 12 mA
        self.assertEqual(level, "FAULT")
        self.assertIn("12.0 mA", text)
        self.assertEqual(self.found({**answers, "connectors": {"J2": {"where": "outside", "normal_v": 12, "dead": False}}}, parts={**PARTS, "R1": ("1k", *PARTS["R1"][1:])}).get("J2.1 dead"), None)

    def test_wrong_voltage_at_a_pin_without_a_diode(self):
        answers = {"connectors": {"J2": {"where": "outside", "normal_v": 5, "wrong_v": 24}}, "clamps": CLAMPS, "chips": CHIPS}
        self.assertEqual(self.found(answers)["J2.2 wrong"][0], "FAULT")                              # 9 V over 33 ohm
        self.assertEqual(self.found(answers)["J2.1 wrong"][0], "LOOK")                               # 9 V over 3.3 kohm is fine, but the diode conducts

    def test_live_short_turned_and_long_cable(self):
        found = self.found({"connectors": {"J1": {"where": "outside", "normal_v": 12, "live": True, "turned": True}, "J2": {"where": "outside", "short": True, "dead": True, "cable_m": 30}}})
        self.assertIn("24 V", found["J1.1 live"][1])
        self.assertIn("1 PLUG_12V on 2 GND", found["J1 turned"][1])
        self.assertIn("U2.3", found["J2.3 short"][1])
        self.assertLessEqual({"J2.3 backwards", "J2 cable"}, set(found))

    def test_inside_the_box_asks_less(self):
        for where, keys in (("inside", ["what", "normal_v", "dead", "turned"]), ("bench", ["what", "wrong_v", "short"]), ("outside", [k for k in p.QUESTIONS if k != "where"])):
            self.assertEqual([k for r, k, _ in p.missing(self.circuit(), {"connectors": {"J1": {"where": where}}}) if r == "J1"], keys)

    def test_accepted_with_a_reason_stays_visible(self):
        found = self.found({"accepted": {"J2.2,3 direct": "only on the bench"}})
        self.assertEqual(found["J2.2,3 direct"][0], "ACCEPTED")
        self.assertIn("only on the bench", found["J2.2,3 direct"][1])
        self.assertEqual(self.found({"accepted": {"J2.2,3 direct": ""}})["J2.2,3 direct"][0], "LOOK")

    def test_missing_data_sheet_values_are_listed_not_guessed(self):
        open_ = p.findings(self.circuit(), {"clamps": {"SMBJ12CA": {"working_v": 12, "clamp_v": 19.9}}})[1]
        self.assertIn(("clamps", "SMBJ12CA", "source"), open_)
        self.assertIn(("clamps", "SMBJ15A", "working_v"), open_)

    def test_asks_saves_each_answer_and_accepts_not_known(self):
        typed, saved, said, answers = iter(["12 V supply", "out", "twelve", "12.6", "", "y", "q"]), [], [], {}
        p.ask(self.circuit(), answers, lambda: saved.append(json.dumps(answers)), read=lambda text: next(typed), write=said.append)
        self.assertEqual(answers["connectors"]["J1"], {"what": "12 V supply", "where": "outside", "normal_v": 12.6, "live": True})
        self.assertEqual(len(saved), 4)
        self.assertTrue(any("number" in s for s in said))

    def test_answers_from_the_chat(self):
        code, _, _ = self.run_tool("--set", "J2.where=outside", "J2.normal_v=1=±10 2=2,5", "J2.dead=yes")
        self.assertEqual(json.loads(self.answers.read_text(encoding="utf-8"))["connectors"]["J2"], {"where": "outside", "normal_v": {"1": 10, "2": 2.5}, "dead": True})
        for wrong in ("J2.normal_v=9=10", "J7.where=outside", "J2.colour=red", "J2.dead=maybe"):
            with self.assertRaises(SystemExit):
                self.run_tool("--set", wrong)

    def test_never_waits_for_an_answer_without_a_terminal(self):
        code, out, err = self.run_tool("--ask")                     # stdin of a test run or of an AI is no terminal
        self.assertEqual(code, 0)
        self.assertIn("J1.where", out)
        self.assertIn("--set", err)

    def test_start_writes_places_for_everything_open(self):
        self.run_tool("--start")
        data = json.loads(self.answers.read_text(encoding="utf-8"))
        self.assertIsNone(data["connectors"]["J1"]["where"])
        self.assertIn("SMBJ12CA", data["clamps"])
        self.assertEqual(p.missing(self.circuit(), data), p.missing(self.circuit(), {}))

    def test_a_fault_ends_with_code_1(self):
        self.answers.write_text(json.dumps({"connectors": {"J2": {"where": "outside", "normal_v": 13}}, "clamps": CLAMPS}), encoding="utf-8")
        self.assertEqual(self.run_tool()[0], 1)

    def test_the_rules_and_the_reviewers_name_it(self):
        self.assertIn("## Circuit Protection", (ROOT / "docs/engineering-standards.md").read_text(encoding="utf-8"))
        for name in ("docs/engineering-standards.md", ".claude/agents/ee-reviewer.md", ".codex/agents/ee-reviewer.toml"):
            self.assertIn("tools.schematic.protection", (ROOT / name).read_text(encoding="utf-8"), name)


if __name__ == "__main__":
    unittest.main()
