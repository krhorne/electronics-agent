"""Fields of thin wires in free space: a method-of-moments solver like NEC, with straight segments and linear currents between them.
All in metres, seconds, volts. `python -m tools.emi check` compares it with results from the textbooks. Needs numpy.

Each segment has a radius much smaller than its length, and is much shorter than the wavelength. The current is on the axis, the field is
taken on the surface. A sheet of metal is a grid of wires; it leaks a little, so nothing may lie closer to it than about a mesh.
With the metal floor, matrix(f, floor=True), a wire that touches z = 0 is joined to it, like the earth wire of a computer. End a wire a little above
the floor if it is not to be joined."""
import numpy as np

np.seterr(all="ignore")          # numpy with Apple's library warns about nothing in products of matrices; solve() checks the result
C0, MU, EPS = 299792458.0, 4e-7 * np.pi, 8.8541878128e-12
GAUSS = np.polynomial.legendre.leggauss


class Wires:
    def __init__(self):
        self.nodes, self.index, self.segments, self.radii = [], {}, [], []

    def node(self, p):
        key = tuple(np.round(np.asarray(p, float), 7))
        if key not in self.index:
            self.index[key] = len(self.nodes)
            self.nodes.append(np.array(key))
        return self.index[key]

    def wire(self, points, radius, longest):
        """Through these points; returns the numbers of all its nodes, in order."""
        out = [self.node(points[0])]
        for a, b in zip(points, points[1:]):
            a, b = np.asarray(a, float), np.asarray(b, float)
            n = max(1, int(np.ceil(np.linalg.norm(b - a) / longest - 1e-9)))
            for i in range(1, n + 1):
                k = self.node(a + (b - a) * i / n)
                if not any(set(s) == {out[-1], k} for s in self.segments[-4000:]):
                    self.segments.append((out[-1], k))
                    self.radii.append(radius)
                out.append(k)
        return out

    def ready(self):
        self.N = np.array(self.nodes)
        s = np.array(self.segments)
        self.a, self.b, self.r = self.N[s[:, 0]], self.N[s[:, 1]], np.array(self.radii)
        d = self.b - self.a
        self.L = np.linalg.norm(d, axis=1)
        self.t, self.mid, n = d / self.L[:, None], (self.a + self.b) / 2, len(s)
        # A basis current comes to a node on one segment and leaves on another. A node with n segments has n - 1 of them.
        at = {}
        for i, (p, q) in enumerate(s):
            at.setdefault(p, []).append((i, 0))
            at.setdefault(q, []).append((i, 1))
        rows, self.basis = [], {}
        for k, ends in at.items():
            for other in ends[1:]:
                row = np.zeros(2 * n)
                (i, e), (j, f) = ends[0], other
                row[i + n * e] = 1 if e == 1 else -1             # half of the triangle: 1 at end e, along +t
                row[j + n * f] = 1 if f == 0 else -1
                self.basis.setdefault(k, []).append(len(rows))
                rows.append(row)
        # Where a wire touches z = 0 its current may go on into the floor, as the mirror image of the wire. matrix() closes this way when there is no floor.
        self.foot = {}
        for k, ends in at.items():
            if abs(self.N[k][2]) < 1e-6:
                row, (i, e) = np.zeros(2 * n), ends[0]
                row[i + n * e] = 1 if e == 1 else -1
                self.foot[k] = len(rows)
                rows.append(row)
        self.B = np.array(rows)
        # The part of the integrals that doesn't depend on the frequency, 1/R, exactly for the inner one.
        x, w = GAUSS(12)
        x, w = (x + 1) / 2, w / 2
        P = np.zeros((n, n))                                     # charge on charge
        F = np.zeros((2, 2, n, n))                               # current on current: ends of the observer, of the source
        reach = np.sqrt((self.r[:, None] ** 2 + self.r[None, :] ** 2) / 2)
        for xi, wi in zip(x, w):
            q = self.a + (self.L * xi)[:, None] * self.t         # points on every observing segment
            v = q[:, None, :] - self.a[None, :, :]
            u = np.einsum('ijk,jk->ij', v, self.t)               # along the source segment
            h2 = np.maximum(np.einsum('ijk,ijk->ij', v, v) - u * u, 0) + reach ** 2
            l = self.L[None, :]
            r0, r1 = np.sqrt(u * u + h2), np.sqrt((l - u) ** 2 + h2)
            h = np.sqrt(h2)
            i0 = np.arcsinh((l - u) / h) + np.arcsinh(u / h)     # of 1/R
            i1 = (r1 - r0 + u * i0) / l                          # of (l'/L)/R
            P += wi * i0 * self.L[:, None]
            for e, g in ((0, 1 - xi), (1, xi)):
                F[e, 0] += wi * g * (i0 - i1) * self.L[:, None]
                F[e, 1] += wi * g * i1 * self.L[:, None]
        self.P, self.F, self.tt, self.reach = P, F, self.t @ self.t.T, reach
        x, w = GAUSS(3)
        self.x, self.w = (x + 1) / 2, w / 2
        self.points = self.a[:, None, :] + (self.L[:, None] * self.x)[:, :, None] * self.t[:, None, :]
        return self

    def matrix(self, f, floor=False):
        """`floor`: a large metal floor at z = 0. Everything has a mirror image below it."""
        k, om, n = 2 * np.pi * f / C0, 2 * np.pi * f, len(self.L)
        P, F = self.P.astype(complex), self.F.astype(complex)
        ll = self.L[:, None] * self.L[None, :]
        for i in range(3):
            for j in range(3):
                d = self.points[:, i, None, :] - self.points[None, :, j, :]
                R = np.sqrt(np.einsum('ijk,ijk->ij', d, d) + self.reach ** 2)
                g = (np.exp(-1j * k * R) - 1) / R * ll * self.w[i] * self.w[j]
                P += g
                for e, a in ((0, 1 - self.x[i]), (1, self.x[i])):
                    F[e, 0] += g * a * (1 - self.x[j])
                    F[e, 1] += g * a * self.x[j]
        tt = self.tt
        if floor:                                                # far away: three points on each segment are enough
            mirror = np.array([1, 1, -1])
            tm = self.t @ (self.t * -mirror).T                   # the image's current; its charge has the other sign
            FM = np.zeros((2, 2, n, n), complex)
            for i in range(3):
                for j in range(3):
                    d = self.points[:, i, None, :] - (self.points[:, j, :] * mirror)[None]
                    R = np.sqrt(np.einsum('ijk,ijk->ij', d, d))
                    g = np.exp(-1j * k * R) / R * ll * self.w[i] * self.w[j]
                    P -= g
                    for e, a in ((0, 1 - self.x[i]), (1, self.x[i])):
                        FM[e, 0] += g * a * (1 - self.x[j])
                        FM[e, 1] += g * a * self.x[j]
        Z = np.empty((2 * n, 2 * n), complex)
        for e in (0, 1):
            for g in (0, 1):
                sign = (1 if e else -1) * (1 if g else -1)
                Z[e * n:(e + 1) * n, g * n:(g + 1) * n] = 1j * om * MU / (4 * np.pi) * (tt * F[e, g] + (tm * FM[e, g] if floor else 0)) + sign * P / ll / (4j * np.pi * om * EPS)
        Z = self.B @ Z @ self.B.T
        if not floor and self.foot:                              # nothing to go into: no current there
            k = list(self.foot.values())
            Z[k, :] = Z[:, k] = 0
            Z[k, k] = 1e15
        return Z

    def at(self, node):
        """The basis current through a node with exactly two segments, or from a wire's end into the floor; there a source or a load can sit."""
        if node in self.foot and node not in self.basis:
            return self.foot[node]
        assert len(self.basis.get(node, ())) == 1, "not in the middle of a wire"
        return self.basis[node][0]

    def solve(self, Z, V):
        I = np.linalg.solve(Z, V)
        if not np.isfinite(I).all() or np.linalg.norm(Z @ I - V) > 1e-6 * np.linalg.norm(V):
            raise ArithmeticError("no solution")
        return I

    def wave(self, f, E, direction):
        """What a plane wave with the field E (V/m, a vector) from there drives into the wires."""
        k = 2 * np.pi * f / C0 * np.asarray(direction, float)
        n, out = len(self.L), np.zeros(2 * len(self.L), complex)
        for i in range(3):
            e = np.exp(-1j * self.points[:, i, :] @ k) * (self.t @ np.asarray(E, float)) * self.L * self.w[i]
            out[:n] += e * (1 - self.x[i])
            out[n:] += e * self.x[i]
        return self.B @ out

    def moments(self, I):
        """Current times length of every segment, for a solution (basis currents)."""
        half = self.B.T @ I
        n = len(self.L)
        return ((half[:n] + half[n:]) / 2 * self.L)[:, None] * self.t


def field(moments, places, points, f):
    """E in V/m of small dipoles at `places` (their moments in A m) at `points`, near terms included."""
    k = 2 * np.pi * f / C0
    d = points[:, None, :] - places[None, :, :]
    r = np.linalg.norm(d, axis=2)
    u = d / r[:, :, None]
    along = np.einsum('ijk,jk->ij', u, moments)
    near = 1 / (1j * k * r) + 1 / (1j * k * r) ** 2
    g = 1j * k * MU * C0 * np.exp(-1j * k * r) / (4 * np.pi * r)
    return np.einsum('ij,ijk->ik', g * (1 + near), -moments[None] + 0j) + np.einsum('ij,ijk->ik', g * (1 + 3 * near) * along, u)


def sheet(w, xs, ys, z):
    """A sheet as a grid of wires with radius 0.08 of the mesh: that gives the capacitance of a full sheet (checks())."""
    for i, x in enumerate(xs):
        m = abs(xs[min(i + 1, len(xs) - 1)] - xs[max(i - 1, 0)]) / 2
        w.wire([(x, y, z) for y in ys], 0.08 * m, 1)
    for i, y in enumerate(ys):
        m = abs(ys[min(i + 1, len(ys) - 1)] - ys[max(i - 1, 0)]) / 2
        w.wire([(x, y, z) for x in xs], 0.08 * m, 1)


def plates(side, gap, n):
    """Capacitance of two square plates over eps A / d, from evenly charged squares."""
    d = side / n
    c = (np.arange(n) + 0.5) * d
    x, y = (v.ravel() for v in np.meshgrid(c, c))
    dx, dy = x[:, None] - x[None], y[:, None] - y[None]

    def potential(z):
        s = 0
        for u in (0.5, -0.5):
            for v in (0.5, -0.5):
                p, q = dx + u * d, dy + v * d
                r = np.sqrt(p * p + q * q + z * z)
                s = s + np.sign(u * v) * (p * np.log(q + r + 1e-30) + q * np.log(p + r + 1e-30) - (z * np.arctan2(p * q, z * r) if z else 0))
        return s
    q = np.linalg.solve((potential(0) - potential(gap)) / (4 * np.pi * EPS), np.full(n * n, 0.5))
    return float(q.sum() * d * d / (EPS * side ** 2 / gap))


def checks():
    out = []

    def told(what, got, want, tolerance, source):
        ok = abs(got - want) <= tolerance
        out.append(dict(what=what, got=float(f"{got:.4g}"), expected=want, tolerance=tolerance, source=source, right=bool(ok)))

    f = 300e6
    lam = C0 / f

    def dipole(length, radius, n):
        w = Wires()
        nodes = w.wire([(0, 0, -length / 2), (0, 0, 0), (0, 0, length / 2)], radius, length / n)
        w.ready()
        b = w.at(w.node((0, 0, 0)))
        V = np.zeros(len(w.B), complex)
        V[b] = 1
        return w, np.linalg.solve(w.matrix(f), V), b
    w, I, b = dipole(lam / 2, lam * 1e-14, 40)
    z = 1 / I[b]
    told("half-wave dipole, extremely thin: resistance, ohm", z.real, 73.1, 2, "Balanis, Antenna Theory: 73.1 + j42.5 for an infinitely thin wire")
    told("half-wave dipole, extremely thin: reactance, ohm", z.imag, 42.5, 2, "the same")
    # Energy: what goes in comes out as radiation, over a sphere far away.
    x, wx = GAUSS(24)
    ph = np.arange(24) * 2 * np.pi / 24
    far = 1000.0
    pts = np.array([[far * np.sqrt(1 - c * c) * np.cos(p), far * np.sqrt(1 - c * c) * np.sin(p), far * c] for c in x for p in ph])
    weights = np.repeat(wx, 24) * 2 * np.pi / 24

    def radiated(w, I, f):
        e = field(w.moments(I), w.mid, pts, f)
        return float(((abs(e) ** 2).sum(axis=1) * weights).sum() * far ** 2 / (2 * MU * C0))
    told("half-wave dipole: radiated over fed power", radiated(w, I, f) / (0.5 * I[b].real), 1, 0.02, "energy")
    # A small square loop.
    f2, a = 100e6, 0.02
    w = Wires()
    w.wire([(0, 0, 0), (a / 2, 0, 0), (a, 0, 0), (a, a, 0), (0, a, 0), (0, 0, 0)], 0.0002, a / 8)
    w.ready()
    b = w.at(w.node((a / 2, 0, 0)))
    V = np.zeros(len(w.B), complex)
    V[b] = 1
    I = np.linalg.solve(w.matrix(f2), V)
    e = np.linalg.norm(field(w.moments(I), w.mid, np.array([[30.0, 0, 0]]), f2))
    told("small loop: field against 131.6e-16 f^2 A I / r", e / (131.6e-16 * f2 ** 2 * a * a * abs(I[b]) / 30), 1, 0.05, "Ott, Electromagnetic Compatibility Engineering, eq. 12-1 without the floor")
    g = 4 * 2e-7 * a * (np.log(a / 0.0002) - 0.774)
    told("small loop: inductance against the formula", (1 / I[b]).imag / (2 * np.pi * f2) / g, 1, 0.05, "Grover, square of round wire, 8e-7 a (ln(a/r) - 0.774)")
    # What a wave drives through the middle of a short dipole, against what the same dipole sends (reciprocity).
    w, I, b = dipole(lam / 2, lam * 1e-14, 20)
    V = w.wave(f, (0, 0, 1), (1, 0, 0))
    told("half-wave dipole: open voltage in a wave of 1 V/m, over lambda / pi", abs(np.linalg.solve(w.matrix(f), V)[b] / I[b]) / (lam / np.pi), 1, 0.05, "effective length of a half-wave dipole")
    # The same dipole 0.3 wavelengths over a floor, against two dipoles without one.
    def two(floor):
        w = Wires()
        for z in (0.3 * lam,) if floor else (0.3 * lam, -0.3 * lam):
            w.wire([(-lam / 4, 0, z), (0, 0, z), (lam / 4, 0, z)], lam * 1e-3, lam / 40)
        w.ready()
        V = np.zeros(len(w.B), complex)
        V[w.at(w.node((0, 0, 0.3 * lam)))] = 1
        if not floor:
            V[w.at(w.node((0, 0, -0.3 * lam)))] = -1
        return 1 / np.linalg.solve(w.matrix(f, floor), V)[w.at(w.node((0, 0, 0.3 * lam)))]
    told("dipole over a floor: difference to a dipole and its image, ohm", abs(two(True) - two(False)), 0, 0.5, "mirror images")
    # A rod standing on the floor: half of a dipole, if its foot is really joined to the floor.
    w = Wires()
    w.wire([(0, 0, 0), (0, 0, lam / 4)], lam * 1e-14, lam / 80)
    w.ready()
    b = w.at(w.node((0, 0, 0)))
    V = np.zeros(len(w.B), complex)
    V[b] = 1
    z = 1 / np.linalg.solve(w.matrix(f, floor=True), V)[b]
    told("quarter-wave rod on the floor: resistance, ohm", z.real, 36.55, 1, "Balanis: half of a dipole, 36.5 + j21.25 for an infinitely thin rod")
    told("quarter-wave rod on the floor: reactance, ohm", z.imag, 21.25, 1, "the same")
    # A grid as a sheet: two square plates, 60 mm, 10 mm apart.
    side, l, n = 0.06, 0.01, 8
    w, d = Wires(), side / n
    for z in (0, -l):
        sheet(w, [i * d for i in range(n + 1)], [i * d for i in range(n + 1)], z)
    w.wire([(side / 2, side / 2, 0), (side / 2, side / 2, -l / 2), (side / 2, side / 2, -l)], 0.0003, l / 4)
    w.ready()
    b = w.at(w.node((side / 2, side / 2, -l / 2)))
    V = np.zeros(len(w.B), complex)
    V[b] = 1
    c = -1 / ((1 / np.linalg.solve(w.matrix(1e6), V)[b]).imag * 2e6 * np.pi)
    told("two plates of wire grid: capacitance over eps A / d", c / (EPS * side ** 2 / l), plates(side, l, 30), 0.08, "plates() below: charge on squares, another method")
    return out

