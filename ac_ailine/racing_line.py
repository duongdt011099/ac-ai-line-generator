"""Racing line optimisation and speed profile."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage, sparse
from scipy.interpolate import CubicSpline
from scipy.optimize import lsq_linear

from .centerline import Centerline, resample, left_normals, tangents


def _diff_matrix(n: int, order: int, closed: bool):
    if order == 1:
        coeffs, offs = [-1.0, 1.0], [0, 1]
    else:
        coeffs, offs = [1.0, -2.0, 1.0], [-1, 0, 1]
    rows, cols, vals = [], [], []
    rng = range(n) if closed else range(1, n - 1) if order == 2 else range(n - 1)
    for r, i in enumerate(rng):
        for c, o in zip(coeffs, offs):
            rows.append(r)
            cols.append((i + o) % n)
            vals.append(c)
    return sparse.csr_matrix((vals, (rows, cols)), shape=(len(rng), n))


def _curvature(xz: np.ndarray, closed: bool) -> np.ndarray:
    pts = np.vstack([xz, xz[:1]]) if closed else xz
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    cs = CubicSpline(s, pts, bc_type="periodic" if closed else "not-a-knot")
    ss = s[:-1] if closed else s
    d1, d2 = cs(ss, 1), cs(ss, 2)
    return (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / np.maximum(np.linalg.norm(d1, axis=1) ** 3, 1e-9)


def _energy(alpha, c, n, closed, w=None):
    """J = sum w_i * theta_i^2 / l_i  (weighted integral of curvature^2 ds) + gradient.

    theta_i: turning angle at node i, l_i: half the two adjacent segments.
    w_i (default 1) says how much curvature at node i costs.
    Nodes may only slide along their fixed normals, so J is spacing-invariant.
    """
    r = c + n * alpha[:, None]
    if closed:
        a = r - np.roll(r, 1, 0)        # r_i - r_{i-1}
        b = np.roll(r, -1, 0) - r       # r_{i+1} - r_i
    else:
        a = r[1:-1] - r[:-2]
        b = r[2:] - r[1:-1]
    if w is None:
        w = 1.0
    elif not closed:
        w = w[1:-1]
    la = np.linalg.norm(a, axis=1).clip(1e-6)
    lb = np.linalg.norm(b, axis=1).clip(1e-6)
    cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
    dot = np.einsum("ij,ij->i", a, b)
    th = np.arctan2(cross, dot)
    ell = 0.5 * (la + lb)
    J = np.sum(w * th * th / ell)
    # gradients
    aperp = np.c_[-a[:, 1], a[:, 0]] / (la * la)[:, None]
    bperp = np.c_[-b[:, 1], b[:, 0]] / (lb * lb)[:, None]
    dth_da, dth_db = -aperp, bperp
    f1 = (2 * w * th / ell)[:, None]
    f2 = (w * th * th / (ell * ell))[:, None]
    dJ_da = f1 * dth_da - f2 * (0.5 * a / la[:, None])
    dJ_db = f1 * dth_db - f2 * (0.5 * b / lb[:, None])
    g = np.zeros_like(r)
    if closed:
        g += dJ_da - dJ_db                    # node i
        g -= np.roll(dJ_da, -1, 0)            # node i-1 receives -dJ_{i}/da
        g += np.roll(dJ_db, 1, 0)             # node i+1 receives +dJ_{i}/db
    else:
        g[1:-1] += dJ_da - dJ_db
        g[:-2] -= dJ_da
        g[2:] += dJ_db
    return J, np.einsum("ij,ij->i", g, n)


def _node_speed(line, closed, **speed_kw):
    pts = np.vstack([line, line[:1]]) if closed else line
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    s = s[:-1] if closed else s
    k = _curvature(line, closed)
    v, _, _, lap = speed_profile(s, k, closed, **speed_kw)
    # along-track acceleration (braking < 0)
    if closed:
        ds = np.r_[np.diff(s), s[1] - s[0]]
        a_long = (np.roll(v, -1) ** 2 - v ** 2) / 2 / np.maximum(ds, 1e-6)
    else:
        a_long = np.gradient(v ** 2 / 2, s)
    return v, k, lap, a_long


def _energy_total(alpha, c, n, closed, w, bz, lam, h):
    """Curvature energy + lam * sum(bz_i * (alpha_{i+1} - alpha_i)^2 / h).

    The second term charges for moving sideways across the track inside braking
    zones (bz = 1 there), so lane changes happen before the braking point."""
    J, g = _energy(alpha, c, n, closed, w)
    if lam <= 0 or bz is None:
        return J, g
    if closed:
        d = np.roll(alpha, -1) - alpha
        g2 = lam * 2 * bz * d / h
        J += lam * np.sum(bz * d * d) / h
        g = g + np.roll(g2, 1) - g2
    else:
        d = np.diff(alpha)
        g2 = lam * 2 * bz[:-1] * d / h
        J += lam * np.sum(bz[:-1] * d * d) / h
        g = g.copy()
        g[1:] += g2
        g[:-1] -= g2
    return J, g


def optimise(cl: Centerline, margin: float = 1.0, spacing: float = 3.0,
             iterations: int = 3, refine_passes: int = 5, mu: float = 1.3, a_acc: float = 6.0,
             a_brake: float = 11.0, v_max: float = 85.0, brake_lane_penalty: float = 0.01,
             wall_left=None, wall_right=None, wall_clear: float = 2.5, log=print):
    """Racing line.

    1. Minimum-curvature line: each node of the (resampled) centreline may slide
       along its normal by alpha (left = +) inside -(w_right - margin) .. (w_left - margin);
       minimise sum(theta_i^2 / l_i) with L-BFGS-B (bounded, analytic gradient).
       Where a wall stands at the track edge (wall_left / wall_right: distance from the
       centreline to the wall along the normal, per centreline point), the line also stays
       wall_clear m from it: margin is measured to the middle of the car, so 1.2 m from a
       kerb is fine but 1.2 m from a wall leaves the car's side ~20 cm off it.
    2. No lane changes while braking: the minimum-curvature line often crosses the
       track inside a braking zone (it starts setting up the corner while the car is
       braking hard). AI cars given that line lock up / run wide. Moving sideways in
       braking zones is charged (brake_lane_penalty), so the line is on the outside
       before the braking point, as a driver would be.
    3. Grip-weighted passes: curvature only costs time where the car is using its
       grip (mid-corner, and while braking / accelerating hard). We weight each node
       by its total grip use (sqrt((v^2 |kappa|)^2 + a_long^2) / mu g)^2 from the
       speed estimate, smoothed, re-solve (still with 2.), and keep whichever pass
       gives the best estimated lap.
    """
    from scipy.optimize import minimize
    from scipy import ndimage
    big = np.full(len(cl.xz), 1e3)
    wall_l = big if wall_left is None else np.minimum(wall_left, 1e3)
    wall_r = big if wall_right is None else np.minimum(wall_right, 1e3)
    cxz, cy, wl, wr, dwl, dwr = resample(cl.xz, spacing, cl.closed, cl.y, cl.w_left, cl.w_right, wall_l, wall_r)
    n = left_normals(cxz, cl.closed)
    ub = np.maximum(np.minimum(wl - margin, dwl - wall_clear), 0.0)
    lb = -np.maximum(np.minimum(wr - margin, dwr - wall_clear), 0.0)
    held = int(np.sum((dwl - wall_clear < wl - margin) | (dwr - wall_clear < wr - margin)))
    if held:
        log(f"walls: the line keeps {wall_clear:.1f} m from walls at the track edge "
            f"({held * spacing:,.0f} m of track has one close)")
    if not cl.closed:
        lb[[0, -1]], ub[[0, -1]] = 0.0, 0.0
    bad = lb > ub
    lb[bad], ub[bad] = 0.0, 0.0
    bounds = list(zip(lb, ub))
    opts = {"maxiter": 5000 * max(1, iterations), "maxcor": 30, "ftol": 1e-13, "gtol": 1e-10}
    speed_kw = dict(mu=mu, a_acc=a_acc, a_brake=a_brake, v_max=v_max)
    mode = "wrap" if cl.closed else "nearest"
    h = spacing

    def braking_zone(a_long):
        return ndimage.maximum_filter1d((a_long < -0.3 * a_brake).astype(float), 3, mode=mode)

    def solve(alpha, w, bz):
        return minimize(_energy_total, alpha, args=(cxz, n, cl.closed, w, bz, brake_lane_penalty, h),
                        jac=True, method="L-BFGS-B", bounds=bounds, options=opts).x

    def sideways_while_braking(alpha, a_long):
        d = np.abs(np.diff(np.r_[alpha, alpha[:1]] if cl.closed else np.r_[alpha, alpha[-1]]))
        return float(d[a_long < -0.3 * a_brake].sum())

    alpha = solve(np.zeros(len(cxz)), None, None)
    v, k, lap0, a_long = _node_speed(cxz + n * alpha[:, None], cl.closed, **speed_kw)
    move0 = sideways_while_braking(alpha, a_long)
    # 2. move lane changes out of the braking zones
    for _ in range(3 if brake_lane_penalty > 0 else 0):
        alpha = solve(alpha, None, braking_zone(a_long))
        v, k, lap, a_long = _node_speed(cxz + n * alpha[:, None], cl.closed, **speed_kw)
    best, best_lap = alpha, _node_speed(cxz + n * alpha[:, None], cl.closed, **speed_kw)[2]
    lap1 = best_lap
    # 3. grip-weighted passes
    sig = 15.0 / spacing
    for _ in range(refine_passes):
        lat = v * v * np.abs(k)
        use = np.clip(np.hypot(lat, a_long) / (mu * 9.81), 0, 1)
        w = 0.05 + ndimage.gaussian_filter1d(use ** 2, sig, mode=mode)
        w /= w.mean()
        alpha = solve(alpha, w, braking_zone(a_long) if brake_lane_penalty > 0 else None)
        v, k, lap, a_long = _node_speed(cxz + n * alpha[:, None], cl.closed, **speed_kw)
        if lap < best_lap - 1e-3:
            best, best_lap = alpha, lap
        else:
            break
    alpha = best
    a_long = _node_speed(cxz + n * alpha[:, None], cl.closed, **speed_kw)[3]
    line = cxz + n * alpha[:, None]
    log(f"optimiser: {len(cxz)} nodes, est. lap {lap0:.2f}s (min curvature) -> {lap1:.2f}s (no lane changes "
        f"while braking) -> {best_lap:.2f}s (grip-weighted); sideways movement while braking "
        f"{move0:.0f} m -> {sideways_while_braking(alpha, a_long):.0f} m per lap")
    return line, cy, alpha, cxz, wl, wr


@dataclass
class RacingLine:
    xz: np.ndarray
    y: np.ndarray
    s: np.ndarray          # cumulative distance
    curvature: np.ndarray  # signed 1/m
    side_left: np.ndarray
    side_right: np.ndarray
    speed: np.ndarray      # m/s
    gas: np.ndarray
    brake: np.ndarray
    lap_time: float
    closed: bool


def spline_line(line_xz: np.ndarray, closed: bool, spacing: float = 1.0):
    pts = np.vstack([line_xz, line_xz[:1]]) if closed else line_xz
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    cs = CubicSpline(s, pts, bc_type="periodic" if closed else "not-a-knot")
    n = max(10, int(round(s[-1] / spacing)))
    sn = np.linspace(0, s[-1], n, endpoint=not closed)
    p = cs(sn)
    d1, d2 = cs(sn, 1), cs(sn, 2)
    k = (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) / np.maximum(np.linalg.norm(d1, axis=1) ** 3, 1e-9)
    return p, sn, k


def vertical_curvature(s, y, closed, smooth=8.0):
    """d2y/ds2 along the line (1/m), smoothed over ~`smooth` m: < 0 over a crest (the car goes
    light, v^2 * kv below 0), > 0 in a compression (the car is pressed into the road)."""
    sp = float(np.median(np.diff(s))) if len(s) > 1 else 1.0
    mode = "wrap" if closed else "nearest"
    yy = ndimage.gaussian_filter1d(np.asarray(y, float), smooth / sp, mode=mode)
    d2y = np.gradient(np.gradient(yy, sp), sp)
    return ndimage.gaussian_filter1d(d2y, smooth / sp, mode=mode)


def speed_profile(s, k, closed, mu=1.3, a_acc=6.0, a_brake=11.0, v_max=85.0, g=9.81, kv=None):
    """Forward/backward pass with a friction ellipse. Returns v (m/s).

    kv: vertical curvature (vertical_curvature). The grip the tyres have depends on how hard
    the car is pressed into the road, g + v^2 * kv: over a crest (Raidillon at Spa) the car
    goes light while it is turning, so it must be slower there. Compressions add grip, but
    only half of it is counted (cap +0.3 g): the AI has to be stable at the bottom too."""
    n = len(s)
    if kv is None:
        kv = np.zeros(n)
    kv = np.where(kv > 0, 0.5 * kv, kv)

    def g_eff(v, kvi):
        return np.clip(g + v * v * kvi, 0.15 * g, 1.3 * g)

    # corner speed with the load: v^2 |k| = mu (g + v^2 kv)  ->  v^2 = mu g / (|k| - mu kv)
    den = np.abs(k) - mu * kv
    v_corner = np.sqrt(mu * g / np.maximum(den, 1e-6))
    v_corner = np.where(den > 1e-6, v_corner, np.inf)
    # and never so fast over a crest that the car takes off (keep at least 0.25 g of load)
    v_crest = np.where(kv < -1e-6, np.sqrt(0.75 * g / np.maximum(-kv, 1e-6)), np.inf)
    v_lim = np.minimum(np.minimum(v_corner, v_crest), v_max)
    # vertical curvature per point, repeated like the other arrays for the passes below
    kvv = np.tile(kv, 3 if closed else 1)
    ds = np.diff(s)
    ds = np.r_[ds, ds[-1]] if not closed else np.r_[ds, (s[1] - s[0])]
    reps = 3 if closed else 1
    vl = np.tile(v_lim, reps)
    kk = np.tile(np.abs(k), reps)
    dss = np.tile(ds, reps)
    m = len(vl)

    def avail(v, kabs, amax, kvi=0.0):
        lat = v * v * kabs / (mu * g_eff(v, kvi))
        return amax * np.sqrt(np.clip(1 - lat * lat, 0, 1))

    def avail_brake(v, kabs, kvi=0.0):
        # Brake (mostly) in a straight line: braking power drops off quickly once the
        # car is turning, so the speed is already down before turn-in. A friction
        # ellipse here would mean trail-braking at the limit, and AI cars that are given
        # those brake points lock up / run wide into the corner.
        ge = g_eff(v, kvi)
        lat = np.clip(v * v * kabs / (mu * ge), 0, 1)
        return a_brake * (ge / g) * max(0.1, (1 - lat) ** 2)

    v = vl.copy()
    for i in range(1, m):           # acceleration
        a = avail(v[i - 1], kk[i - 1], a_acc, kvv[i - 1]) * max(0.15, 1 - v[i - 1] / v_max)
        v[i] = min(v[i], np.sqrt(v[i - 1] ** 2 + 2 * a * dss[i - 1]))
    for i in range(m - 2, -1, -1):  # braking
        a = avail_brake(v[i + 1], kk[i + 1], kvv[i + 1])
        v[i] = min(v[i], np.sqrt(v[i + 1] ** 2 + 2 * a * dss[i]))
    v = v[n:2 * n] if closed else v
    dv = np.gradient(v ** 2 / 2, s) if not closed else \
        (np.roll(v, -1) ** 2 - v ** 2) / 2 / ds
    gas = np.clip(dv / a_acc, 0, 1)
    gas[(np.abs(dv) < 0.3) & (v > 5)] = np.maximum(gas[(np.abs(dv) < 0.3) & (v > 5)], 0.35)
    brake = np.clip(-dv / a_brake, 0, 1)
    lap = float(np.sum(ds / np.maximum(v, 1.0)))
    return v, gas, brake, lap
