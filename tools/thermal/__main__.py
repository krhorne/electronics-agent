"""python -m tools.thermal check [--output checks.json]     the solver against five textbook cases, two of OpenFOAM and one of random rays, under a minute. Mac only, needs numpy."""
import argparse
import sys

from .checks import main

p = argparse.ArgumentParser(prog="python -m tools.thermal", description=__doc__)
sub = p.add_subparsers(dest="what", required=True)
sub.add_parser("check").add_argument("--output")
sys.exit(main(p.parse_args().output))
