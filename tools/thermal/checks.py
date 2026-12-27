"""flow.cpp against five things known from textbooks.   python -m tools.thermal check   (under a minute, on the Mac)"""
import concurrent.futures as cf
import json
import math
import pathlib

import numpy as np

from .grid import AIR, Model, compiled, lines

SIGMA = 5.670374e-8


def cavity(ra, want):
    """Air between a warm and a cold wall, floor and roof insulated: G. de Vahl Davis 1983, the standard test for such programs."""
    L, n = 50.0, 44
    s = (1 - np.cos(np.linspace(0, np.pi, n + 1))) / 2 * L       # finer at the walls
    s = 0.6 * s + 0.4 * np.linspace(0, L, n + 1)
    nu, pr, dT = 1.6e-5, 0.71, 1.0
    g = ra * nu * nu / pr / (dT / 293.15 * (L * 1e-3) ** 3)
    k = 0.026
    x = np.concatenate([[-1], s, [L + 1]])
    m = Model(x, [0, 10], s, room=20.0, g=(0, 0, -g), slip=("-y", "+y"), rays=0, air=dict(nu=nu, k=k, rc=k / (nu / pr)))
    m.fill(m.where(-1, 0, 0, 10, 0, L), 1e4, fixed=20.5)
    m.fill(m.where(L, L + 1, 0, 10, 0, L), 1e4, fixed=19.5)
    m.run(40 if ra < 5e5 else 25, 2)
    q = (k * (20.5 - m.T[1, 0, :]) / (m.d[0][1] / 2) * m.d[2]).sum() / L
    return dict(what=f"warm and cold wall, Ra = {ra:.0e}: Nusselt number", got=q * L / k / dT, expected=want, tolerance_rel=0.03, source="de Vahl Davis 1983, Int. J. Num. Meth. Fluids 3")


def layers():
    """Heat through plastic, still air (no gravity) and aluminium, one behind the other."""
    m = Model([0, 10], [0, 10], lines([0, 1, 3, 8, 10, 11], lambda z: 1.0), room=20, g=(0, 0, 0), slip=("-x", "+x", "-y", "+y"), rays=0)
    m.fill(m.where(0, 10, 0, 10, 0, 1), 1e4, fixed=60)
    m.fill(m.where(0, 10, 0, 10, 1, 3), 0.2)
    m.fill(m.where(0, 10, 0, 10, 8, 10), 160)
    m.fill(m.where(0, 10, 0, 10, 10, 11), 1e4, fixed=20)
    m.run(60, 1)
    q = m.balance["into_table"]                                   # what arrives less what leaves is zero; take the plastic's drop instead
    got = 0.2 * (60 - m.T[0, 0, 1]) / 0.5e-3
    return dict(what="plastic, still air, aluminium: heat through them, W/m2", got=got, expected=40 / (2e-3 / 0.2 + 5e-3 / AIR["k"] + 2e-3 / 160), tolerance_rel=0.01, source="resistances in series", left_over=q)


def plates():
    """Radiation between two black squares, as far apart as they are wide."""
    e = lines([-21, -20, 0, 20, 21], lambda x: 2.0)
    x = lines([-20, 20], lambda x: 2.0, grow=(-30, 30))
    m = Model(x, x, e, room=20, g=(0, 0, 0), sides_open=("-x", "+x", "-y", "+y", "-z", "+z"), rays=400, air=dict(nu=1.7e-5, k=1e-6, rc=1135))
    m.fill(m.where(-20, 20, -20, 20, -21, -20), 1e4, eps=1.0, fixed=80)
    m.fill(m.where(-20, 20, -20, 20, 20, 21), 1e4, eps=1.0, fixed=20)
    m.run(0.02, 2)
    got = m.rad[m.where(-20, 20, -20, 20, 20, 21)].sum() / (SIGMA * 0.04 ** 2 * (353.15 ** 4 - 293.15 ** 4))
    return dict(what="two black squares facing each other: share of the radiation that arrives", got=got, expected=0.1998, tolerance_rel=0.03, source="view factor for L/D = 1, Incropera, table 13.2")


def upright(dT=30.0, H=60.0):
    """A warm plate standing in open air."""
    y = lines([0, 60], lambda v: 3.0)
    x = lines([0, 1, 2.5, 6, 12], lambda v: 0.5 if v < 2.5 else 0.9, grow=(45,))
    z = lines([0, 3, 57, H], lambda v: 0.75 if v < 3 or v > 57 else 1.8, grow=(-30, 130))
    m = Model(x, y, z, room=20, sides_open=("+x", "-z", "+z"), slip=("-x", "-y", "+y"), rays=0)
    m.fill(m.where(0, 1, 0, 60, 0, H), 1e4, fixed=20 + dT)
    m.run(9, 3)
    tm = 273.15 + 20 + dT / 2
    a = AIR["k"] / AIR["rc"]
    ra = 9.81 * dT / tm * (H * 1e-3) ** 3 / (AIR["nu"] * a)
    pr = AIR["nu"] / a
    nu = 0.68 + 0.670 * ra ** 0.25 / (1 + (0.492 / pr) ** (9 / 16)) ** (4 / 9)
    i = int(np.argmax(m.c[0] > 1))                                # the first box of air
    z = (m.c[2] > 0) & (m.c[2] < H)
    front = (AIR["k"] * (20 + dT - m.T[i][:, z]) / (m.d[0][i] / 2 * 1e-3) * m.d[1][:, None] * m.d[2][z][None, :] * 1e-6).sum()
    return dict(what="warm plate, 60 mm high, standing in open air: heat into the air, W", got=front, expected=nu * AIR["k"] / (H * 1e-3) * 0.06 * H * 1e-3 * dT, tolerance_rel=0.12, source="Churchill and Chu 1975, laminar, itself about +-10 %")


def job(q):
    f, a = q
    r = globals()[f](*a)
    r["right"] = bool(abs(r["got"] / r["expected"] - 1) <= r["tolerance_rel"])
    return r


def main(output=None):
    compiled()
    with cf.ThreadPoolExecutor(5) as pool:
        out = list(pool.map(job, [("cavity", (1e5, 4.519)), ("cavity", (1e6, 8.800)), ("layers", ()), ("plates", ()), ("upright", ())]))
    for r in out:
        print("right" if r["right"] else "WRONG", r["what"], f"{r['got']:.4g}, expected {r['expected']:.4g}")
    if output:
        pathlib.Path(output).write_text(json.dumps(out, indent=1, default=float) + "\n")
    return sum(not r["right"] for r in out)
