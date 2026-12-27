"""What stands around the wires: digital signals as sources, traces, the antennas of a test site, and the limits. Needs numpy.

Fields are peak values in V/m; dbuv() gives the effective value in dBuV/m that a receiver shows and a limit means."""
import math

import numpy as np

from . import wires


def edge(rise_20_80):
    """Edge from 0 to 100 % of a straight ramp, from the 20 to 80 % time of a data sheet."""
    return rise_20_80 / 0.6


def harmonic(f, clock, volts, ramp, duty=(0.45, 0.5), slow=1.2e5):
    """Peak of the source's line at or next to f (Hz), for a trapezoid of this clock; `ramp`: 0 to 100 %, s. Even lines come from a duty that
    is not exactly one half: the worst within `duty`. Of a clock below `slow` two lines fall into the receiver's 120 kHz."""
    n = np.maximum(1, np.round(np.asarray(f, float) / clock))
    d = np.max([abs(np.sin(np.pi * n * k)) for k in np.linspace(*duty, 51)], axis=0) if clock > 1e7 else 1
    return (2 if clock < slow else 1) * 2 * volts * d / (np.pi * n) * abs(np.sinc(n * clock * ramp))


def microstrip(width, height, er):
    """(impedance in ohm, effective permittivity) of a trace over its ground, Hammerstad; width and height in the same unit."""
    u = width / height
    if u <= 1:
        eff = (er + 1) / 2 + (er - 1) / 2 * (1 / math.sqrt(1 + 12 / u) + 0.04 * (1 - u) ** 2)
        return 60 / math.sqrt(eff) * math.log(8 / u + u / 4), eff
    eff = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 / u)
    return 120 * math.pi / math.sqrt(eff) / (u + 1.393 + 0.667 * math.log(u + 1.444)), eff


def through(load, z0, eff, length, f):
    """Impedance of a load seen through a trace of this length (m)."""
    t = 1j * np.tan(2 * np.pi * f * length * math.sqrt(eff) / wires.C0)
    return z0 * (load + z0 * t) / (z0 + load * t)


def antennas(distance, around=0.0, angles=24, heights=np.arange(1, 4.01, 0.25)):
    """Points of a test site: `distance` (m) outside of the set-up's radius `around`, all round, 1 to 4 m high."""
    r = distance + around
    return np.array([[r * math.cos(p), r * math.sin(p), h] for p in np.arange(angles) * 2 * np.pi / angles for h in heights])


def strongest(w, current, f, points, floor=True):
    """Strongest field in V/m at these points, vertical or horizontal, with the reflection of the metal floor at z = 0."""
    m = w.moments(current)
    e = wires.field(m, w.mid, points, f)
    if floor:
        e = e + wires.field(m * [-1, -1, 1], w.mid * [1, 1, -1], points, f)
    r = np.linalg.norm(points[:, :2], axis=1)
    side = (-points[:, 1] * e[:, 0] + points[:, 0] * e[:, 1]) / r
    return float(max(abs(e[:, 2]).max(), abs(side).max()))


def dbuv(peak):
    return 20 * np.log10(np.maximum(peak, 1e-12) / math.sqrt(2) * 1e6)


def limit(f, rule="EN 55032 B"):
    """Quasi-peak limit in dBuV/m at 3 m, 30 MHz to 1 GHz. FCC: 47 CFR 15.109, read on 2026-12-26; class A is given there for 10 m, here with
    10.5 dB more for 3 m; at the edge of two bands the lower one holds. EN 55032 (= CISPR 32): the usual figures, the standard itself is not free
    to read; class A is the 10 m value and 10 dB."""
    if not 30e6 <= f <= 1e9:
        raise ValueError("These limits hold from 30 MHz to 1 GHz")
    if rule == "EN 55032 B":
        return 40.0 if f <= 230e6 else 47.0
    if rule == "EN 55032 A":
        return 50.0 if f <= 230e6 else 57.0
    if rule == "FCC B":
        return 40.0 if f <= 88e6 else 43.5 if f <= 216e6 else 46.0 if f <= 960e6 else 54.0
    if rule == "FCC A":
        return 10.5 + (39.1 if f <= 88e6 else 43.5 if f <= 216e6 else 46.4 if f <= 960e6 else 49.5)
    raise ValueError(rule)
