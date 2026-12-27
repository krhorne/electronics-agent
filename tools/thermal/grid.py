"""A model for flow.cpp: boxes with a material in each. Lengths in mm outside, metres in the file. Needs numpy."""
import math
import os
import pathlib
import struct
import subprocess
import sys
import tempfile

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
PROGRAM = HERE.parents[1] / "build" / "thermal" / "flow"
AIR = dict(nu=1.70e-5, k=0.0272, rc=1127 * 1.0065)             # air at 40 C, 1 bar: m2/s, W/mK, J/m3K (VDI heat atlas, dry air)


def lines(fixed, step, grow=()):
    """Grid lines through all `fixed` places, at most `step(x)` apart. `grow`: (start, end) stretches outside, each box 1.35 times the last."""
    out = [fixed[0]]
    for a, b in zip(fixed, fixed[1:]):
        n = max(1, math.ceil((b - a) / step((a + b) / 2) - 1e-6))
        out += [a + (b - a) * i / n for i in range(1, n + 1)]
    for end in grow:
        up = end > out[-1]
        x = out[-1] if up else out[0]
        h, far = abs(out[-1] - out[-2]) if up else abs(out[1] - out[0]), abs(end - x)
        parts = []
        while sum(parts) < far:
            h = min(h * 1.35, 14)
            parts.append(h)
        parts = [q * far / sum(parts) for q in parts]
        for q in parts:
            x += q if up else -q
            out = [*out, x] if up else [x, *out]
    return np.array(out)


def compiled():
    """The solver; compiles it if it is missing or older than flow.cpp. Mac only: it uses Apple's Accelerate and Dispatch."""
    source = HERE / "flow.cpp"
    if not PROGRAM.exists() or PROGRAM.stat().st_mtime < source.stat().st_mtime:
        if sys.platform != "darwin":
            raise RuntimeError("tools.thermal runs on the Mac only")
        PROGRAM.parent.mkdir(parents=True, exist_ok=True)
        new = PROGRAM.with_suffix(f".{os.getpid()}")
        subprocess.run(["clang++", "-O3", "-ffast-math", "-std=c++17", str(source), "-framework", "Accelerate", "-Wno-deprecated-declarations", "-o", str(new)], check=True)
        new.replace(PROGRAM)
    return PROGRAM


class Model:
    def __init__(self, x, y, z, room=23.0, g=(0, 0, -9.81), sides_open=(), slip=(), rays=48, air=AIR, solid_rc=3000.0):
        self.e = [np.asarray(v, float) for v in (x, y, z)]
        self.c = [(v[1:] + v[:-1]) / 2 for v in self.e]
        self.d = [np.diff(v) for v in self.e]
        self.shape = tuple(len(v) for v in self.c)               # arrays here are [x, y, z]
        self.type, self.q = np.zeros(self.shape, np.uint8), np.zeros(self.shape)
        self.k = np.zeros((3, *self.shape))
        self.eps, self.cap = np.zeros(self.shape), np.ones(self.shape)
        self.room, self.g, self.open, self.slip, self.rays, self.air, self.solid_rc = room, g, sides_open, slip, rays, air, solid_rc
        self.name = np.full(self.shape, "", dtype=object)
        self.start = None

    def where(self, x0, x1, y0, y1, z0, z1):
        """The boxes whose middle lies in there."""
        return np.ix_(*[np.nonzero((c > a) & (c < b))[0] for c, a, b in zip(self.c, (x0, y0, z0), (x1, y1, z1))])

    def fill(self, part, k, eps=0.9, name="", fixed=None):
        """`part`: from where(), or a mask of everything. k in W/mK, one or three."""
        self.type[part] = 2 if fixed is not None else 1
        for a, v in enumerate(k if isinstance(k, (tuple, list)) else (k,) * 3):
            self.k[a][part] = v
        self.eps[part] = eps
        self.q[part] = fixed if fixed is not None else 0
        self.name[part] = name

    def heat(self, part, watts):
        """Spread evenly over the volume of these boxes."""
        v = self.volume()[part]
        assert v.size and (self.type[part] == 1).all(), "heat outside a solid"
        self.q[part] += watts * v / v.sum()

    def volume(self):
        return self.d[0][:, None, None] * self.d[1][None, :, None] * self.d[2][None, None, :] * 1e-9

    def write(self, path):
        bits = lambda s: sum(1 << ("-x", "+x", "-y", "+y", "-z", "+z").index(q) for q in s)  # noqa: E731
        with open(path, "wb") as f:
            f.write(struct.pack("6i", *self.shape, bits(self.open), bits(self.slip), self.rays))
            f.write(struct.pack("8d", self.room, *self.g, self.air["nu"], self.air["k"], self.air["rc"], self.solid_rc))
            for d in self.d:
                f.write((d * 1e-3).astype("<f8").tobytes())
            f.write(self.type.transpose(2, 1, 0).tobytes())
            for v in (*self.k, self.q, self.eps, self.cap):
                f.write(v.astype("<f4").transpose(2, 1, 0).tobytes())
            if self.start is not None:
                for v in self.start:
                    f.write(v.astype("<f4").transpose(2, 1, 0).tobytes())

    def begin(self, other):
        """Start from the result of another model of the same thing, usually a coarser one."""
        out = np.stack([other.T, *other.u])
        for a in range(3):                                     # linear between the middles of the boxes, one direction after the other
            i = np.clip(np.searchsorted(other.c[a], self.c[a]) - 1, 0, len(other.c[a]) - 2)
            w = np.clip((self.c[a] - other.c[a][i]) / (other.c[a][i + 1] - other.c[a][i]), 0, 1)
            shape = [1] * 4
            shape[a + 1] = -1
            out = np.take(out, i, axis=a + 1) * (1 - w.reshape(shape)) + np.take(out, i + 1, axis=a + 1) * w.reshape(shape)
        self.start = out
        return self

    def run(self, seconds, threads=4, program=None, quiet=True, limit=1500, probes=(), warm=0):
        program = program or os.environ.get("FLOW") or compiled()
        with tempfile.TemporaryDirectory() as tmp:
            self.write(f"{tmp}/m")
            more = []
            if len(probes):
                pathlib.Path(f"{tmp}/p").write_text("\n".join("%d %d %d" % tuple(q) for q in probes))
                more = [f"{tmp}/p"] + ([str(warm)] if warm else [])
            o = subprocess.run([str(program), f"{tmp}/m", f"{tmp}/r", str(seconds), str(threads), *more], capture_output=True, text=True, timeout=limit)
            if o.returncode:
                raise RuntimeError(o.stdout[-600:] + o.stderr[-600:])
            nx, ny, nz = self.shape
            r = np.fromfile(f"{tmp}/r", "<f4").reshape(-1, nz, ny, nx).transpose(0, 3, 2, 1).astype(float)
        self.log = [s for s in o.stdout.strip().splitlines() if not s.startswith(("probe", "warm"))]
        self.probes = np.array([[float(v) for v in s.split()[1:]] for s in o.stdout.splitlines() if s.startswith("probe")])
        self.warm = np.array([[float(v) for v in s.split()[1:]] for s in o.stdout.splitlines() if s.startswith("warm")])
        if not quiet:
            print(o.stdout)
        self.T, self.u, self.rad, self.later = r[0], r[1:4], r[4], r[5:]           # later: after 1, 3, 10, 30, 60 and 120 minutes
        last = self.log[-1].replace(",", "").split()
        get = lambda w: float(last[last.index(w) + 1])           # noqa: E731
        self.balance = dict(heat_in=get("in"), by_air=get("air"), by_radiation=get("radiation"), into_table=get("fixed"), rest=get("rest"))
        return self
