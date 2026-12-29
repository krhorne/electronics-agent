// Heat and air in and around a box: natural convection, conduction and radiation in one grid of boxes. Steady state, by stepping in time.
//   clang++ -O3 -ffast-math -std=c++17 flow.cpp -framework Accelerate -o flow
//   ./flow MODEL.bin RESULT.bin END_S THREADS [PROBES [WARM_S]]
// PROBES: a file with box numbers i j k, from 0; prints their temperatures 100 times. WARM_S: after that, switch on cold and follow the real
// time for so many seconds: the air keeps the speeds of the steady state, the solids have their real heat capacity (cap in MJ/m3K).
// The model file may end with a start: temperature and three speeds in the middle of every box.
// Air: incompressible, laminar, lifted by g (T - T0) / T (Boussinesq), staggered grid, second order with a limiter, projection. Solids: any
// conductivity per direction. Radiation: rays from every surface, all grey, with what they reflect. The solids' heat capacity is set small on purpose, so that
// the steady state comes in seconds, not in an hour; it does not change the steady state. model.py writes the model and reads the result.
#include <Accelerate/Accelerate.h>
#include <dispatch/dispatch.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <string>
#include <vector>
using std::vector;
typedef vector<double> Vec;

static int TH = 4;
template <class F> void par(int n, F f) {                       // n layers, shared by TH threads
    struct C { F *f; int n; } c{&f, n};
    dispatch_apply_f(TH, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), &c, [](void *p, size_t t) {
        C &c = *(C *)p;
        for (int k = int(c.n * t / TH); k < int(c.n * (t + 1) / TH); k++) (*c.f)(k);
    });
}
template <class F> double sum(int n, F f) {
    vector<double> part(n);
    par(n, [&](int k) { part[k] = f(k); });
    double s = 0;
    for (double p : part) s += p;
    return s;
}

// What the model file holds
struct { int32_t nx, ny, nz, open, slip, rays; } H;             // open, slip: bits for the sides -x +x -y +y -z +z
struct { double T0, g[3], nu, k, rc, solid_rc; } P;             // room, gravity, air, heat capacity of the solids per volume
static int nx, ny, nz, SX, SY, N;
static Vec dx[3];                                                // widths, with one more box at each end
static vector<uint8_t> type;                                     // 0 air, 1 solid, 2 solid with a fixed temperature
static Vec K[3], Q, cap;                                         // conductivity, heat in W (or the fixed temperature), heat capacity factor
static vector<float> eps;

static inline int at(int i, int j, int k) { return i + SX * (j + SY * k); }
static Vec U[3], S[3], T, p, Tm, Um[3];
static int D[3];                                                 // steps in the arrays

static inline double limited(double uu, double c, double d) {    // value on the face: upstream of upstream, upstream, downstream (van Leer)
    double a = c - uu, b = d - c;
    return a * b > 0 ? c + a * b / (a + b) : c;
}

// Preconditioned conjugate gradients: the diagonal, and blocks of boxes for the long waves
struct Solver {
    Vec G[3], diag, r, z, q, d;                                  // conductances to the next box
    vector<int> block;
    int nb = 0;
    vector<double> inv;
    Vec cr, cz;
    void ready(bool coarse) {
        r.assign(N, 0); z = q = d = r;
        if (!coarse) return;
        int bx = std::max(1, int(ceil(nx / 13.))), by = std::max(1, int(ceil(ny / 11.))), bz = std::max(1, int(ceil(nz / 9.)));
        int mx = (nx + bx - 1) / bx, my = (ny + by - 1) / by, mz = (nz + bz - 1) / bz;
        block.assign(N, -1);
        vector<int> seen(mx * my * mz, -1);
        for (int k = 1; k <= nz; k++) for (int j = 1; j <= ny; j++) for (int i = 1; i <= nx; i++) {
            int c = at(i, j, k), b = (i - 1) / bx + mx * ((j - 1) / by + my * ((k - 1) / bz));
            if (diag[c] == 0) continue;
            if (seen[b] < 0) seen[b] = nb++;
            block[c] = seen[b];
        }
        vector<double> A(size_t(nb) * nb, 0.);
        for (int c = 0; c < N; c++) if (block[c] >= 0) {
            A[size_t(block[c]) * nb + block[c]] += diag[c] * (1 + 1e-9);
            for (int a = 0; a < 3; a++) if (G[a][c] != 0) {
                int u = block[c], v = block[c + D[a]];
                A[size_t(u) * nb + v] -= G[a][c]; A[size_t(v) * nb + u] -= G[a][c];
            }
        }
        __CLPK_integer n = nb, info;
        char lo = 'L';
        dpotrf_(&lo, &n, A.data(), &n, &info);
        if (!info) dpotri_(&lo, &n, A.data(), &n, &info);
        if (info) { fprintf(stderr, "coarse matrix %d\n", int(info)); exit(1); }
        inv = std::move(A);
        cr.assign(nb, 0); cz = cr;
    }
    void mul(const Vec &x, Vec &y) {
        par(nz, [&](int k) { for (int j = 1; j <= ny; j++) for (int i = 1, c = at(1, j, k + 1); i <= nx; i++, c++)
            y[c] = diag[c] == 0 ? 0 : diag[c] * x[c] - G[0][c] * x[c + 1] - G[0][c - 1] * x[c - 1] - G[1][c] * x[c + SX] - G[1][c - SX] * x[c - SX] - G[2][c] * x[c + D[2]] - G[2][c - D[2]] * x[c - D[2]]; });
    }
    double dot(const Vec &a, const Vec &b) {
        return sum(nz, [&](int k) { double s = 0; for (int j = 1; j <= ny; j++) for (int c = at(1, j, k + 1), e = c + nx; c < e; c++) s += a[c] * b[c]; return s; });
    }
    void precondition() {
        if (nb) {
            static vector<Vec> own;
            own.resize(TH);
            par(TH, [&](int th) { Vec &w = own[th]; w.assign(nb, 0.); for (int c = int(int64_t(N) * th / TH); c < int(int64_t(N) * (th + 1) / TH); c++) if (block[c] >= 0) w[block[c]] += r[c]; });
            std::fill(cr.begin(), cr.end(), 0.);
            for (auto &w : own) for (int b = 0; b < nb; b++) cr[b] += w[b];
            cblas_dsymv(CblasColMajor, CblasLower, nb, 1, inv.data(), nb, cr.data(), 1, 0, cz.data(), 1);
        }
        par(nz, [&](int k) { for (int j = 1; j <= ny; j++) for (int c = at(1, j, k + 1), e = c + nx; c < e; c++) z[c] = diag[c] ? r[c] / diag[c] + (nb ? cz[block[c]] : 0) : 0; });
    }
    int solve(Vec &x, const Vec &b, double tol, int most) {
        mul(x, q);
        par(nz + 2, [&](int k) { for (int c = k * D[2]; c < (k + 1) * D[2]; c++) r[c] = diag[c] ? b[c] - q[c] : 0; });
        double b2 = dot(b, b), r2 = dot(r, r);
        if (r2 <= tol * tol * b2) return 0;
        precondition();
        d = z;
        double rz = dot(r, z);
        for (int n = 1; n <= most; n++) {
            mul(d, q);
            double a = rz / dot(d, q);
            par(nz, [&](int k) { for (int j = 1; j <= ny; j++) for (int c = at(1, j, k + 1), e = c + nx; c < e; c++) { x[c] += a * d[c]; r[c] -= a * q[c]; } });
            if (dot(r, r) <= tol * tol * b2) return n;
            precondition();
            double was = rz;
            rz = dot(r, z);
            par(nz, [&](int k) { for (int j = 1; j <= ny; j++) for (int c = at(1, j, k + 1), e = c + nx; c < e; c++) d[c] = z[c] + rz / was * d[c]; });
        }
        return most;
    }
} press, warm;

// Radiation
struct Face { int cell; float area, eps; };
static vector<Face> faces;
static vector<int32_t> hit;                                      // the face each ray ends on, -1: the room
static Vec rad;                                                  // W into every box
static const double SIGMA = 5.670374e-8;

static void shoot() {
    vector<int32_t> number(size_t(N) * 6, -1);
    vector<int> side;
    for (int k = 1; k <= nz; k++) for (int j = 1; j <= ny; j++) for (int i = 1; i <= nx; i++) {
        int c = at(i, j, k), n[3] = {i, j, k}, m[3] = {nx, ny, nz};
        if (!type[c] || eps[c] <= 0) continue;
        double w[3] = {dx[0][i], dx[1][j], dx[2][k]};
        for (int s = 0; s < 6; s++) {
            int a = s / 2, up = s & 1;
            if ((up && n[a] == m[a]) || (!up && n[a] == 1)) continue;
            if (type[c + (up ? D[a] : -D[a])]) continue;
            number[size_t(c) * 6 + s] = int(faces.size());
            faces.push_back({c, float(w[(a + 1) % 3] * w[(a + 2) % 3]), eps[c]});
            side.push_back(s);
        }
    }
    int R = H.rays, F = int(faces.size());
    hit.assign(size_t(F) * R, -1);
    vector<Vec> edge(3);
    int m[3] = {nx, ny, nz};
    for (int a = 0; a < 3; a++) { edge[a].assign(m[a] + 2, 0); for (int i = 1; i <= m[a]; i++) edge[a][i] = edge[a][i - 1] + dx[a][i]; }   // edge[i]: the upper side of box i
    int parts = 64;
    par(parts, [&](int part) {
        std::mt19937 rng(1234 + part);
        std::uniform_real_distribution<double> rnd(0, 1);
        for (int f = int(int64_t(F) * part / parts); f < int(int64_t(F) * (part + 1) / parts); f++) {
            int c = faces[f].cell, n0[3] = {c % SX, (c / SX) % SY, c / D[2]}, s = side[f], a = s / 2, b = (a + 1) % 3, e = (a + 2) % 3;
            for (int r = 0; r < R; r++) {
                double r2 = (r + rnd(rng)) / R, ph = 2 * M_PI * rnd(rng), q = sqrt(r2), v[3], x[3];
                v[a] = (s & 1 ? 1 : -1) * sqrt(1 - r2) + 1e-12; v[b] = q * cos(ph) + 1e-12; v[e] = q * sin(ph) + 1e-12;
                x[a] = s & 1 ? edge[a][n0[a]] : edge[a][n0[a] - 1];
                x[b] = edge[b][n0[b] - 1] + rnd(rng) * dx[b][n0[b]]; x[e] = edge[e][n0[e] - 1] + rnd(rng) * dx[e][n0[e]];
                int n[3] = {n0[0], n0[1], n0[2]};
                n[a] += s & 1 ? 1 : -1;
                for (;;) {
                    double best = 1e9; int w = 0;
                    for (int d = 0; d < 3; d++) { double t = ((v[d] > 0 ? edge[d][n[d]] : edge[d][n[d] - 1]) - x[d]) / v[d]; if (t < best) { best = t; w = d; } }
                    for (int d = 0; d < 3; d++) x[d] += best * v[d];
                    x[w] = v[w] > 0 ? edge[w][n[w]] : edge[w][n[w] - 1];
                    n[w] += v[w] > 0 ? 1 : -1;
                    if (n[w] < 1 || n[w] > m[w]) break;
                    int c2 = at(n[0], n[1], n[2]);
                    if (type[c2]) { hit[size_t(f) * R + r] = number[size_t(c2) * 6 + 2 * w + (v[w] > 0 ? 0 : 1)]; if (hit[size_t(f) * R + r] < 0) hit[size_t(f) * R + r] = -2; break; }
                }
            }
        }
    });
}
// Grey surfaces: what one reflects may leave, or warm another. J: what a surface sends out, its own radiation and what it reflects, over
// SIGMA. For each: eps / (1 - eps) A (T^4 - J) = sum of G (J - J of the other). G of a pair is half from the rays of each, so nothing is lost.
static double radiate() {                                        // returns what goes to the room
    int F = int(faces.size()), R = H.rays;
    static vector<Vec> own;
    static Vec J, G;                                             // J stays from call to call: near the steady state two rounds are enough
    Vec t4(F), away(TH, 0.);
    for (int f = 0; f < F; f++) { double t = T[faces[f].cell] + 273.15; t4[f] = t * t * t * t; }
    double room = pow(P.T0 + 273.15, 4);
    auto shared = [&](Vec &sum, auto ray) {                      // sum: from the rays of all threads
        par(TH, [&](int th) {
            Vec &w = own[th];
            std::fill(w.begin(), w.end(), 0.);
            for (int f = int(int64_t(F) * th / TH); f < int(int64_t(F) * (th + 1) / TH); f++) for (int r = 0; r < R; r++) ray(th, w, f, hit[size_t(f) * R + r], double(faces[f].area) / R);
        });
        par(TH, [&](int th) { for (int f = int(int64_t(F) * th / TH); f < int(int64_t(F) * (th + 1) / TH); f++) { sum[f] = 0; for (auto &w : own) sum[f] += w[f]; } });
    };
    bool first = own.empty();
    if (first) {
        own.assign(TH, Vec(F)); G.assign(F, 0.); J = t4;
        shared(G, [&](int, Vec &w, int f, int o, double g) { if (o == -1) w[f] += g; else if (o >= 0) { w[f] += .5 * g; w[o] += .5 * g; } });
    }
    Vec in(F);
    for (int round = 0; round < (first ? 500 : 2); round++) {
        shared(in, [&](int, Vec &w, int f, int o, double g) { if (o == -1) w[f] += g * room; else if (o >= 0) { w[f] += .5 * g * J[o]; w[o] += .5 * g * J[f]; } });
        double most = 0;
        for (int f = 0; f < F; f++) {
            double e = faces[f].eps, j = (e * faces[f].area * t4[f] + (1 - e) * in[f]) / (e * faces[f].area + (1 - e) * G[f]);
            most = std::max(most, fabs(j - J[f])); J[f] = j;
        }
        if (most < 1e-7 * room) break;
    }
    Vec got(F);
    shared(got, [&](int th, Vec &w, int f, int o, double g) {
        if (o == -1) { double q = SIGMA * g * (J[f] - room); w[f] -= q; away[th] += q; }
        else if (o >= 0) { double q = .5 * SIGMA * g * (J[f] - J[o]); w[f] -= q; w[o] += q; }
    });
    std::fill(rad.begin(), rad.end(), 0.);
    for (int f = 0; f < F; f++) rad[faces[f].cell] += got[f];
    double s = 0;
    for (double a : away) s += a;
    return s;
}

int main(int argc, char **argv) {
    if (argc < 5) return 1;
    FILE *in = fopen(argv[1], "rb");
    double end = atof(argv[3]);
    TH = atoi(argv[4]);
    auto get = [&](void *to, size_t size, size_t n) { if (fread(to, size, n, in) != n) { fprintf(stderr, "short file\n"); exit(1); } };
    get(&H, sizeof H, 1); get(&P, sizeof P, 1);
    nx = H.nx; ny = H.ny; nz = H.nz; SX = nx + 2; SY = ny + 2; N = SX * SY * (nz + 2);
    D[0] = 1; D[1] = SX; D[2] = SX * SY;
    int m[3] = {nx, ny, nz};
    for (int a = 0; a < 3; a++) { dx[a].assign(m[a] + 2, 0); get(&dx[a][1], 8, m[a]); dx[a][0] = dx[a][1]; dx[a][m[a] + 1] = dx[a][m[a]]; }
    type.assign(N, 9);                                           // 9: outside
    Q.assign(N, 0); eps.assign(N, 0); T.assign(N, P.T0); cap.assign(N, 1);
    for (int a = 0; a < 3; a++) K[a].assign(N, 0);
    auto field = [&](auto &to, auto one) { vector<decltype(one)> v(nx); for (int k = 1; k <= nz; k++) for (int j = 1; j <= ny; j++) { get(v.data(), sizeof one, nx); for (int i = 1; i <= nx; i++) to[at(i, j, k)] = v[i - 1]; } };
    field(type, uint8_t()); for (int a = 0; a < 3; a++) field(K[a], float()); field(Q, float()); field(eps, float()); field(cap, float());
    Vec start[4];
    bool started = fgetc(in) != EOF;
    if (started) { fseek(in, -1, SEEK_CUR); for (auto &s : start) { s.assign(N, 0); field(s, float()); } }
    fclose(in);
    auto fluid = [&](int c) { return type[c] == 0; };
    double hmin = 1;
    for (int a = 0; a < 3; a++) for (int i = 1; i <= m[a]; i++) hmin = std::min(hmin, dx[a][i]);
    for (int a = 0; a < 3; a++) { U[a].assign(N, 0); S[a] = U[a]; Um[a] = U[a]; press.G[a].assign(N, 0); warm.G[a].assign(N, 0); }
    p.assign(N, 0); Tm = p; rad = p; press.diag.assign(N, 0); warm.diag.assign(N, 0);
    vector<uint8_t> on[3];                                       // faces with air on both sides; 2: a face to the open
    for (int a = 0; a < 3; a++) on[a].assign(N, 0);
    double heat = 0;
#define EACH for (int k = 1; k <= nz; k++) for (int j = 1; j <= ny; j++) for (int i = 1; i <= nx; i++)
    EACH {
        int c = at(i, j, k), n[3] = {i, j, k};
        double w[3] = {dx[0][i], dx[1][j], dx[2][k]};
        if (type[c] == 2) T[c] = Q[c]; else heat += Q[c];
        for (int a = 0; a < 3; a++) {
            double A = w[(a + 1) % 3] * w[(a + 2) % 3], w2 = dx[a][n[a] + 1];
            if (n[a] < m[a]) {
                int o = c + D[a];
                if (fluid(c) && fluid(o)) { on[a][c] = 1; double G = A / (.5 * (w[a] + w2)); press.G[a][c] = G; press.diag[c] += G; press.diag[o] += G; }
                double k1 = fluid(c) ? P.k : K[a][c], k2 = fluid(o) ? P.k : K[a][o], g = A / (.5 * w[a] / k1 + .5 * w2 / k2);
                warm.G[a][c] = g; warm.diag[c] += g; warm.diag[o] += g;
            } else if (fluid(c) && (H.open >> (2 * a + 1) & 1)) { on[a][c] = 2; press.diag[c] += A / (.5 * w[a]); }
            if (n[a] == 1 && fluid(c) && (H.open >> (2 * a) & 1)) { on[a][c - D[a]] = 2; press.diag[c] += A / (.5 * w[a]); }
        }
    }
    press.ready(true);
    if (started) {
        EACH { int c = at(i, j, k); if (type[c] != 2) T[c] = start[0][c]; for (int a = 0; a < 3; a++) if (on[a][c]) U[a][c] = on[a][c] == 1 ? .5 * (start[a + 1][c] + start[a + 1][c + D[a]]) : start[a + 1][c]; }
        for (int a = 0; a < 3; a++) for (int c = D[a]; c < N; c++) if (on[a][c - D[a]] == 2 && type[c - D[a]] == 9 && type[c] != 9) U[a][c - D[a]] = start[a + 1][c];
    }
    double dt = .8 * hmin * hmin / (6 * std::max(P.nu, P.k / P.rc)), dtmax = std::min(dt, .008), umax = 0;
    dt = started ? dtmax / 2 : dtmax / 4;
    if (H.rays) shoot();
    Vec rate(N), rhs(N), base = warm.diag, vol(N, 0), keep;
    double toroom = 0, t = 0, shown = 0, avg = 0, flowed = 0, table = 0, was = 0, lastdt = 0;
    EACH vol[at(i, j, k)] = dx[0][i] * dx[1][j] * dx[2][k];
    int step = 0, itp = 0, itt = 0;
    vector<int> probes;
    if (argc > 5) if (FILE *pf = fopen(argv[5], "r")) { int a, b, c; while (fscanf(pf, "%d %d %d", &a, &b, &c) == 3) probes.push_back(at(a + 1, b + 1, c + 1)); fclose(pf); }
    double probed = 0;
    double avg_from = .7 * end;
    for (; t < end; step++) {
        // 1. the air's momentum
        for (int a = 0; a < 3; a++) {
            int b = (a + 1) % 3, e = (a + 2) % 3;
            const Vec &u = U[a];
            par(nz + 1, [&](int k) {
                if (a != 2 && k == 0) return;
                for (int j = a == 1 ? 0 : 1; j <= ny; j++) for (int i = a == 0 ? 0 : 1; i <= nx; i++) {
                    int c = at(i, j, k);
                    if (!on[a][c]) continue;
                    int n[3] = {i, j, k}, o = c + D[a];
                    if (on[a][c] == 2) {                         // the edge of the model: only the pressure and the lift
                        S[a][c] = u[c] * (1 - dt * .5);
                        continue;
                    }
                    double w0 = dx[a][n[a]], w1 = dx[a][n[a] + 1], wa = .5 * (w0 + w1), f = 0;
                    // along
                    double hi = .5 * (u[c] + u[o]), lo = .5 * (u[c] + u[c - D[a]]);
                    double vh = hi > 0 ? limited(u[c - D[a]], u[c], u[o]) : (n[a] + 2 <= m[a] ? limited(u[o + D[a]], u[o], u[c]) : u[o]);
                    double vl = lo > 0 ? (n[a] >= 2 ? limited(u[c - 2 * D[a]], u[c - D[a]], u[c]) : u[c - D[a]]) : limited(u[o], u[c], u[c - D[a]]);
                    f -= (hi * vh - lo * vl) / wa;
                    f += P.nu * ((u[o] - u[c]) / w1 - (u[c] - u[c - D[a]]) / w0) / wa;
                    // across, both ways
                    for (int x : {b, e}) {
                        int s = D[x];
                        double w = dx[x][n[x]];
                        for (int up = 0; up < 2; up++) {
                            int nb = up ? c + s : c - s;
                            bool edge = up ? n[x] == m[x] : n[x] == 1;
                            int vc = up ? c : c - s;             // the crossing speed sits there, and one further along a
                            double cross = (U[x][vc] * w0 + U[x][vc + D[a]] * w1) / (w0 + w1), val, vis = 0;
                            bool other = !edge && on[a][nb];
                            if (other) {
                                double wn = dx[x][n[x] + (up ? 1 : -1)], down = u[nb];
                                bool out = up ? cross > 0 : cross < 0;
                                bool far = out ? !(up ? n[x] == 1 : n[x] == m[x]) : !(up ? n[x] + 1 == m[x] : n[x] - 1 == 1);
                                int fr = out ? (up ? c - s : c + s) : (up ? nb + s : nb - s);
                                val = out ? (far && on[a][fr] ? limited(u[fr], u[c], down) : u[c]) : (far && on[a][fr] ? limited(u[fr], down, u[c]) : down);
                                vis = (down - u[c]) / (.5 * (w + wn));
                            } else if (edge) {                   // the end of the model: open or smooth, or a wall
                                int bit = 2 * x + up;
                                val = u[c];
                                if (!((H.open | H.slip) >> bit & 1)) vis = -u[c] / (.5 * w);
                            } else { val = 0; vis = -u[c] / (.5 * w); }
                            f += (up ? -1 : 1) * cross * val / w + P.nu * vis / w;
                        }
                    }
                    double tm = (T[c] * w1 + T[o] * w0) / (w0 + w1);
                    f -= P.g[a] * (tm - P.T0) / (tm + 273.15);
                    S[a][c] = u[c] + dt * f;
                }
            });
        }
        // 2. pressure (times dt over density): no air may appear or vanish
        par(nz, [&](int k0) { int k = k0 + 1; for (int j = 1; j <= ny; j++) for (int i = 1; i <= nx; i++) {
            int c = at(i, j, k);
            if (!fluid(c)) { rhs[c] = 0; continue; }
            double ax = dx[1][j] * dx[2][k], ay = dx[0][i] * dx[2][k], az = dx[0][i] * dx[1][j];
            rhs[c] = -((S[0][c] - S[0][c - 1]) * ax + (S[1][c] - S[1][c - SX]) * ay + (S[2][c] - S[2][c - D[2]]) * az);
        } });
        if (lastdt) { double f = dt / lastdt; if (f != 1) for (auto &v : p) v *= f; }
        lastdt = dt;
        itp += press.solve(p, rhs, step < 50 ? 1e-3 : 4e-3, 400);
        umax = 0;
        vector<double> um(nz + 1, 0.);
        for (int a = 0; a < 3; a++) par(nz + 1, [&](int k) {
            if (a != 2 && k == 0) return;
            for (int j = a == 1 ? 0 : 1; j <= ny; j++) for (int i = a == 0 ? 0 : 1; i <= nx; i++) {
                int c = at(i, j, k), n[3] = {i, j, k};
                if (!on[a][c]) { U[a][c] = 0; continue; }
                if (on[a][c] == 1) U[a][c] = S[a][c] - (p[c + D[a]] - p[c]) / (.5 * (dx[a][n[a]] + dx[a][n[a] + 1]));
                else if (n[a] == 0) U[a][c] = S[a][c] - p[c + D[a]] / (.5 * dx[a][1]);
                else U[a][c] = S[a][c] + p[c] / (.5 * dx[a][m[a]]);
                um[k] = std::max(um[k], fabs(U[a][c]) / std::min(dx[a][std::max(1, n[a])], dx[a][std::min(m[a], n[a] + 1)]));
            }
        });
        for (double v : um) umax = std::max(umax, v);
        // 3. heat: carried by the air explicitly, conduction implicitly
        if (H.rays && step % 10 == 0) toroom = radiate();
        vector<double> out(nz + 1, 0.);
        par(nz, [&](int k0) { int k = k0 + 1; for (int j = 1; j <= ny; j++) for (int i = 1; i <= nx; i++) {
            int c = at(i, j, k), n[3] = {i, j, k};
            double C = vol[c] / dt * (fluid(c) ? P.rc : P.solid_rc * cap[c]), f = 0;
            if (type[c] == 2) { warm.diag[c] = rhs[c] = 0; continue; }   // not an unknown
            if (fluid(c)) for (int a = 0; a < 3; a++) {
                double A = vol[c] / dx[a][n[a]];
                for (int up = 0; up < 2; up++) {
                    int fc = up ? c : c - D[a], nb = up ? c + D[a] : c - D[a];
                    if (!on[a][fc]) continue;
                    double v = U[a][fc] * (up ? 1 : -1), val;    // positive: out of this box
                    if (on[a][fc] == 2) { val = v > 0 ? T[c] : P.T0; out[k] += v * A * P.rc * (val - P.T0); }
                    else if (v > 0) { int b = up ? c - D[a] : c + D[a]; val = type[b] == 0 ? limited(T[b], T[c], T[nb]) : T[c]; }
                    else { int b = up ? nb + D[a] : nb - D[a]; bool in = up ? n[a] + 2 <= m[a] : n[a] - 2 >= 1; val = in && type[b] == 0 ? limited(T[b], T[nb], T[c]) : T[nb]; }
                    f -= v * A * P.rc * (val - T[c]);
                }
            }
            warm.diag[c] = base[c] + C;
            rhs[c] = C * T[c] + f + Q[c] + rad[c];
        } });
        if (!step) warm.ready(false);
        flowed = 0; for (double v : out) flowed += v;
        itt += warm.solve(T, rhs, 1e-7, 300);
        t += dt;
        if (t > avg_from) { avg += dt; par(nz + 2, [&](int k) { for (int c = k * D[2]; c < (k + 1) * D[2]; c++) { Tm[c] += dt * T[c]; for (int a = 0; a < 3; a++) Um[a][c] += dt * U[a][c]; } }); }
        if (!probes.empty() && t >= probed) { probed += end / 100; printf("probe %.4f", t); for (int c : probes) printf(" %.3f", T[c]); printf("\n"); }
        dt = std::min({dtmax, 1.05 * dt, .45 / std::max(umax, 1e-9)});
        if (t - shown > end / 12 || t >= end) {
            shown = t;
            table = 0;
            EACH { int c = at(i, j, k); if (type[c] == 2) for (int a = 0; a < 3; a++) for (int o : {c - D[a], c + D[a]}) { int g = std::min(c, o); if (o >= 0 && o < N && type[o] != 9 && type[o] != 2) table += warm.G[a][g] * (T[o] - T[c]); } }
            double top = -1e9;
            EACH top = std::max(top, T[at(i, j, k)]);
            printf("t %.2f s step %d dt %.2f ms, pressure %d heat %d rounds, highest %.3f C (%+.3f), in %.4f W, out by air %.4f radiation %.4f fixed %.4f, rest %+.4f\n",
                   t, step + 1, dt * 1e3, itp / (step + 1), itt / (step + 1), top, top - was, heat, flowed, toroom, table, heat - flowed - toroom - table);
            fflush(stdout);
            was = top;
            if (!(top < 1e4)) return 2;
        }
    }
    FILE *of = fopen(argv[2], "wb");
    auto put = [&](const Vec &v, double s) { vector<float> x(nx); EACH { x[i - 1] = float(v[at(i, j, k)] * s); if (i == nx) fwrite(x.data(), 4, nx, of); } };
    put(Tm, 1 / avg);
    for (int a = 0; a < 3; a++) {                                // speeds in the middle of the boxes
        Vec mid(N, 0);
        EACH { int c = at(i, j, k); mid[c] = .5 * (Um[a][c] + Um[a][c - D[a]]); }
        put(mid, 1 / avg);
    }
    put(rad, 1);
    if (argc > 6) {
        double length = atof(argv[6]), h = 1, now = 0;
        const double marks[] = {60, 180, 600, 1800, 3600, 7200};
        EACH { int c = at(i, j, k); T[c] = type[c] == 2 ? Q[c] : P.T0; }
        Vec C(N, 0), A[3], B[3], dia(N, 0), b(N), r(N), r0(N), v(N, 0), d(N, 0), s(N), q(N), y(N), w(N);
        for (int a = 0; a < 3; a++) { A[a].assign(N, 0); B[a].assign(N, 0); }     // what a box gives its upper and its lower neighbour a share of
        EACH {
            int c = at(i, j, k), n[3] = {i, j, k};
            if (type[c] == 2) continue;
            C[c] = vol[c] * (fluid(c) ? P.rc : 1e6 * cap[c]);
            for (int a = 0; a < 3; a++) {
                double face = vol[c] / dx[a][n[a]], up = on[a][c] ? U[a][c] * face * P.rc : 0, lo = on[a][c - D[a]] ? U[a][c - D[a]] * face * P.rc : 0;
                A[a][c] = warm.G[a][c] * (n[a] < m[a]) + std::max(0., -up);
                B[a][c] = warm.G[a][c - D[a]] * (n[a] > 1) + std::max(0., lo);
                if (on[a][c] == 2) { rhs[c] = 0; dia[c] += std::max(0., -up); A[a][c] = 0; w[c] += std::max(0., -up) * P.T0; } else dia[c] += A[a][c];
                if (on[a][c - D[a]] == 2) { dia[c] += std::max(0., lo); B[a][c] = 0; w[c] += std::max(0., lo) * P.T0; } else dia[c] += B[a][c];
            }
        }
        Vec inflow = w;
        auto mul = [&](const Vec &x, Vec &o) { par(nz, [&](int k) { for (int j = 1; j <= ny; j++) for (int c = at(1, j, k + 1), e = c + nx; c < e; c++)
            o[c] = C[c] == 0 ? 0 : (dia[c] + C[c] / h) * x[c] - A[0][c] * x[c + 1] - B[0][c] * x[c - 1] - A[1][c] * x[c + SX] - B[1][c] * x[c - SX] - A[2][c] * x[c + D[2]] - B[2][c] * x[c - D[2]]; }); };
        auto over = [&](const Vec &x, Vec &o) { par(nz + 2, [&](int k) { for (int c = k * D[2]; c < (k + 1) * D[2]; c++) o[c] = C[c] == 0 ? 0 : x[c] / (dia[c] + C[c] / h); }); };
        auto all = [&](auto f) { par(nz + 2, [&](int k) { for (int c = k * D[2]; c < (k + 1) * D[2]; c++) f(c); }); };
        size_t mark = 0;
        int rounds = 0, n = 0;
        for (; now < length; n++) {
            if (H.rays) radiate();
            all([&](int c) { b[c] = C[c] == 0 ? 0 : C[c] / h * T[c] + Q[c] + rad[c] + inflow[c]; });
            mul(T, q);
            all([&](int c) { r[c] = C[c] == 0 ? 0 : b[c] - q[c]; r0[c] = r[c]; v[c] = d[c] = 0; });
            double rho = 1, al = 1, om = 1, goal = 1e-14 * warm.dot(b, b);
            for (int it = 0; it < 600 && warm.dot(r, r) > goal; it++, rounds++) {             // BiCGStab
                double rn = warm.dot(r0, r), be = rn / rho * al / om;
                rho = rn;
                all([&](int c) { d[c] = r[c] + be * (d[c] - om * v[c]); });
                over(d, y); mul(y, v);
                al = rho / warm.dot(r0, v);
                all([&](int c) { s[c] = r[c] - al * v[c]; });
                over(s, w); mul(w, q);
                double qq = warm.dot(q, q);
                om = qq > 0 ? warm.dot(q, s) / qq : 0;
                all([&](int c) { T[c] += al * y[c] + om * w[c]; r[c] = s[c] - om * q[c]; });
                if (om == 0) break;
            }
            now += h;
            printf("warm %.1f", now); for (int c : probes) printf(" %.3f", T[c]); printf("\n");
            if (mark < 6 && now >= marks[mark] - 1e-6) { put(T, 1); mark++; }
            double next = std::min(30., h * 1.12);
            if (mark < 6 && now + next > marks[mark]) next = std::max(marks[mark] - now, 1e-3);
            else if (mark < 6 && now + 2 * next > marks[mark]) next = (marks[mark] - now) / 2;
            h = next;
        }
        fprintf(stderr, "warm-up: %d steps, %d rounds\n", n, rounds);
    }
    fclose(of);
    return 0;
}
