"""A copy of a retained KiCad project for the tests that need real KiCad. The retained boards name their footprint libraries by the
Windows folder they were made in; the copy names those of this computer. Without that KiCad reports every library as missing."""
from pathlib import Path
import shutil

from tools.kicad_cli import host

MADE_WITH = "C:/Program Files/KiCad/10.0/share/kicad"


def native_copy(source, target, executable):
    shutil.copytree(source, target)
    table = Path(target) / "fp-lib-table"
    text = table.read_text(encoding="utf-8")
    if MADE_WITH not in text:
        raise RuntimeError(f"No library of {MADE_WITH} in {table}")
    table.write_text(text.replace(MADE_WITH, host.share(executable).as_posix()), encoding="utf-8")
    return Path(target)
