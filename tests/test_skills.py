"""Only skills that AGENTS.md lists, the same ones for every AI, and no MCP server that nobody approved."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = [ROOT / ".claude/skills", ROOT / ".agents/skills"]


def files(folder):
    return {str(p.relative_to(folder)): p.read_bytes().replace(b"\r\n", b"\n") for p in folder.rglob("*") if p.is_file() and p.name != ".DS_Store"}


class SkillTests(unittest.TestCase):
    def test_both_folders_hold_the_same(self):
        one, two = map(files, FOLDERS)
        self.assertEqual(sorted(one), sorted(two))
        self.assertEqual([n for n in one if one[n] != two[n]], [])

    def test_only_listed_skills(self):
        text = (ROOT / "AGENTS.md").read_text(encoding="utf-8").split("## Skills, MCP servers and other tools")[1].split("\n## ")[0]
        listed = set(re.findall(r"^\| `([a-z0-9-]+)` \|", text, re.M))
        for folder in FOLDERS:
            self.assertEqual({p.name for p in folder.iterdir() if p.is_dir()}, listed, folder)

    def test_each_has_a_name_and_a_description(self):
        for path in FOLDERS[0].glob("*/SKILL.md"):
            head = path.read_text(encoding="utf-8").split("---")[1]
            self.assertIn(f"\nname: {path.parent.name}\n", head)
            self.assertGreater(len(re.search(r"\ndescription: (.+)", head)[1]), 100)

    def test_files_named_in_a_skill_exist(self):
        for path in FOLDERS[0].glob("*/SKILL.md"):
            text = path.read_text(encoding="utf-8")
            for name in set(re.findall(r"`((?:projects|docs|tools|tests)/[\w./-]+)`", text)):
                self.assertTrue((ROOT / name).exists(), f"{path.parent.name}: {name}")
            for module in set(re.findall(r"python -m (tools[\w.]+)", text)):
                self.assertTrue((ROOT / (module.replace(".", "/") + ".py")).exists() or (ROOT / module.replace(".", "/") / "__main__.py").exists(), f"{path.parent.name}: {module}")

    def test_no_mcp_server_in_the_repository(self):
        self.assertFalse((ROOT / ".mcp.json").exists())
        for name in (".claude/settings.json", ".codex/config.toml", ".gemini/settings.json"):
            path = ROOT / name
            self.assertFalse(path.exists() and re.search(r"mcp_?servers", path.read_text(encoding="utf-8"), re.I), name)


if __name__ == "__main__":
    unittest.main()
