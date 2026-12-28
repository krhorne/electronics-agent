"""tools.ready: it must find the right Python and programs, say what is lacking, and run on an old Python itself."""
import ast
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from tools import ready

ROOT = Path(__file__).resolve().parents[1]
NEW, OLD = (3, 14, 3), (3, 9, 6)


class ReadyTests(unittest.TestCase):
    def run_it(self, kicad=("10.0.9", "kicad-cli"), pythons=None, cc="/usr/bin/clang++", router=("freerouting",), ais=("claude", "codex")):
        pythons = {sys.executable: (NEW, set(ready.PACKAGES))} if pythons is None else pythons
        found = mock.Mock(side_effect=ValueError(kicad)) if isinstance(kicad, str) else mock.Mock(return_value=kicad)
        with mock.patch.object(ready, "kicad", found), mock.patch.object(ready, "pythons", lambda: list(pythons)), mock.patch.object(ready, "look", pythons.get), mock.patch.object(ready, "compiler", lambda: cc), \
                mock.patch("tools.routing.auto.freerouting", lambda: router), mock.patch.object(ready, "reviewers", lambda: list(ais)), contextlib.redirect_stdout(io.StringIO()) as out:
            code = ready.main()
        return code, out.getvalue()

    def test_all_there(self):
        code, out = self.run_it()
        self.assertEqual(code, 0)
        self.assertNotIn("lacks", out)
        self.assertNotIn("Install nothing", out)

    def test_each_thing_that_can_be_missing(self):
        for given, code, want in (({"kicad": "KiCad CLI not found"}, 1, "MISSING KiCad: KiCad CLI not found"), ({"pythons": {sys.executable: (NEW, {"PIL", "shapely", "gerbonara"})}}, 0, "lacks   numpy"),
                                  ({"pythons": {sys.executable: (OLD, set(ready.PACKAGES))}}, 0, "tested is 3.14"), ({"cc": None}, 0, "lacks   C++ compiler"), ({"router": None}, 0, "lacks   Freerouting"),
                                  ({"ais": ["claude"]}, 0, "only claude was found"), ({"ais": []}, 0, "no AI program was found"), ({"pythons": {}}, 1, "lacks   numpy")):
            with self.subTest(want=want):
                got, out = self.run_it(**given)
                self.assertEqual(got, code)
                self.assertIn(want, out)
                self.assertIn("Install nothing without their yes", out)

    def test_the_list_for_the_user(self):
        found = [("ok", "KiCad", "10.0.9", ""), ("without", "numpy", "does not run: the heat simulation", "README.md"), ("missing", "Pen", "none. Without it: nothing", "a shop")]
        out = ready.lacking(found, "/there/python")
        self.assertNotIn("KiCad", out)
        for want in ("Not on this computer:", " - numpy: does not run: the heat simulation\n   To get it: README.md", " - Pen (no project without it): none.", "without your yes", "Python for the tools: /there/python"):
            self.assertIn(want, out)
        self.assertIn("has everything", ready.lacking(found[:1], None))

    def test_a_new_project_begins_with_the_list(self):
        from tools import report
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(ready, "findings", lambda: ([("without", "numpy", "no heat simulation", "README.md")], None)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(report.main(["new", temp]), 0)
        text = out.getvalue()
        self.assertLess(text.index("How we'll work"), text.index(" - numpy: no heat simulation"))

    def test_the_right_python_is_found_from_the_wrong_one(self):
        code, out = self.run_it(pythons={sys.executable: (OLD, set()), "/there/bin/python": (NEW, {"numpy"})})
        self.assertIn("ok      numpy", out)
        self.assertIn("Use this Python for everything in tools/: /there/bin/python\nIt is not the one", out)
        self.assertEqual(ready.best({"a": (NEW, set()), "b": (OLD, {"numpy"}), "c": (NEW, {"numpy"}), "d": (NEW, {"numpy"})}), "c")

    def test_it_looks_in_the_folder_of_the_readme(self):
        with tempfile.TemporaryDirectory() as temp:
            inside = Path(temp) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            inside.parent.mkdir(parents=True)
            inside.write_text("")
            with mock.patch.object(ready, "HOMES", (temp,)), mock.patch.dict(os.environ):
                os.environ.pop("VIRTUAL_ENV", None)
                self.assertEqual(ready.pythons(), [sys.executable, str(inside)])
            self.assertIsNone(ready.look(str(inside)))                                                # a file that is no Python
        self.assertIn(ready.HOMES[0], (ROOT / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual(ready.look(sys.executable)[0], sys.version_info[:3])

    def test_the_users_name_is_not_printed(self):
        self.assertEqual(ready.short(Path.home() / "x" / "python"), "~" + os.sep + os.path.join("x", "python"))

    def test_it_runs_on_an_old_python(self):
        names = ["tools/ready.py", "tools/__init__.py", "tools/coordinator.py", "tools/routing/__init__.py", "tools/routing/auto.py", *(p.relative_to(ROOT).as_posix() for p in (ROOT / "tools/kicad_cli").glob("*.py"))]
        for name in names:
            if (ROOT / name).is_file():
                ast.parse((ROOT / name).read_text(encoding="utf-8"), name, feature_version=(3, 9))

    def test_the_agents_are_told(self):
        self.assertIn("python3 -m tools.ready", (ROOT / "AGENTS.md").read_text(encoding="utf-8").split("## Design workflow")[1].split("**Requirements:**")[0])

    @unittest.skipUnless(os.environ.get("KICAD_INTEGRATION") == "1", "needs KiCad")
    def test_the_real_kicad(self):
        self.assertIn(ready.kicad()[0], ("10.0.8", "10.0.9"))


if __name__ == "__main__":
    unittest.main()
