"""Where KiCad keeps its libraries, Python and ngspice, on Windows and on macOS.

QUALIFIED: 10.0.8 on Windows (docs/phase2b-stage1.md). 10.0.9 on macOS since December 2026: all tests with
KICAD_INTEGRATION=1 pass on it, and the LED board comes out as in the retained 10.0.8 files, placed and routed.
A new version is added here, and nowhere else, after such a run.
"""
import os
from pathlib import Path
import sys

PYTHON = {"10.0.8": (3, 11), "10.0.9": (3, 9)}          # KiCad -> its own Python, as it was qualified
QUALIFIED = tuple(PYTHON)
MAC = Path("/Applications/KiCad/KiCad.app/Contents")


def require(tool, what):
    if tool.version not in QUALIFIED:
        raise ValueError(f"{what} requires KiCad {' or '.join(QUALIFIED)}; found {tool.version}")


def require_native(pcbnew):
    """For the workers, which run in KiCad's own Python: is this one of the pairs that were qualified?"""
    found = pcbnew.GetBuildVersion(), sys.version_info[:2]
    if found not in PYTHON.items():
        pairs = " or ".join(f"KiCad {kicad} with its own Python {major}.{minor}" for kicad, (major, minor) in PYTHON.items())
        raise ValueError(f"Worker requires {pairs}; found {found[0]} with {found[1][0]}.{found[1][1]}")


def _mac(executable):
    contents = Path(executable).resolve().parent.parent
    return contents if (contents / "SharedSupport").is_dir() else None


def share(executable):
    """The folder that holds symbols/, footprints/, template/ and 3dmodels/."""
    contents = _mac(executable)
    return contents / "SharedSupport" if contents else Path(executable).parent.parent / "share/kicad"


def python(executable=None):
    """KiCad's own Python, which can import pcbnew."""
    if executable is None:
        from .runner import discover
        executable = discover()
    contents = _mac(executable)
    if contents:
        return contents / "Frameworks/Python.framework/Versions/Current/bin/python3"
    return Path(executable).with_name("python.exe" if os.name == "nt" else "python3")


def ngspice(executable):
    contents = _mac(executable)
    if contents:
        return contents / "PlugIns/sim/libngspice.0.dylib"
    return Path(executable).parent / ("ngspice.dll" if os.name == "nt" else "libngspice.so")


def font(size):
    """A plain TrueType font for the drawings."""
    from PIL import ImageFont
    for path in ("C:/Windows/Fonts/arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


if __name__ == "__main__":
    print(share(sys.argv[1]), python(sys.argv[1]), ngspice(sys.argv[1]))
