"""data/ai_hints.ini: per-section tweaks AC applies on top of fast_lane.ai.

Sections AC understands (START / END are fractions of the lap along fast_lane.ai,
measured from point 0; a section may wrap past the line, e.g. START=0.97 END=0.02):

  [HINT_n]       VALUE   speed multiplier through the section (e.g. 0.9 = 10 % slower)
  [BRAKEHINT_n]  VALUE   braking multiplier (< 1 = brake earlier / more gently)
  [DANGER_n]     LEFT / RIGHT   keep away from that side (a wall is close)
  [MAXSPEED_n]   VALUE   speed cap in km/h (not generated)

What we generate, all from the finished line:
  * BRAKEHINT (0.95 / 0.92) only for big stops that are clearly downhill: there the
    car needs longer to stop than the AI expects.
  * HINT (0.95 / 0.92) only for corners taken near the grip limit over a real crest
    (the car goes at least 0.3 g light while turning hard).
  Everywhere else AC's AI corners and brakes from the line itself; mild, rare hints
  keep it from lifting and changing down in fast corners it can take flat.
  * DANGER (0.4-0.8) where a wall is within ~1.5 m of the OUTSIDE of a fast corner,
    off the brakes (needs WALL meshes); walls along straights and in braking zones are
    not flagged.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from .aifile import atomic_write
from .centerline import left_normals


def _runs(mask, closed, merge_gap, min_len):
    """[(i0, i1)] index runs where mask is True (inclusive), merging short gaps."""
    n = len(mask)
    if not mask.any():
        return []
    if mask.all():
        return [(0, n - 1)]
    m = mask.copy()
    if merge_gap > 0:
        m = ndimage.binary_closing(m, np.ones(merge_gap * 2 + 1, bool))
        m |= mask
    if closed and m[0] and m[-1]:          # rotate so no run straddles the end
        shift = int(np.argmin(m))
        idx = np.roll(np.arange(n), -shift)
        m = m[idx]
    else:
        idx = np.arange(n)
    out, i = [], 0
    while i < n:
        if m[i]:
            j = i
            while j + 1 < n and m[j + 1]:
                j += 1
            if j - i + 1 >= min_len:
                out.append((int(idx[i]), int(idx[j])))
            i = j + 1
        else:
            i += 1
    return out


def _wall_points(wall_tris, step=0.5):
    """Points along the edges of the wall triangles, in xz (walls are vertical)."""
    if wall_tris is None or len(wall_tris) == 0:
        return None
    P = wall_tris[:, :, [0, 2]]
    pts = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        A, B = P[:, a], P[:, b]
        L = np.linalg.norm(B - A, axis=1)
        k = np.clip(np.ceil(L / step).astype(int), 1, 2000)
        for kk in np.unique(k):
            sel = k == kk
            t = np.linspace(0, 1, kk + 1)
            pts.append((A[sel, None, :] + (B - A)[sel, None, :] * t[None, :, None]).reshape(-1, 2))
    return np.unique(np.round(np.concatenate(pts), 2), axis=0)


def wall_distances(cl, wall_tris, reach=4.0, step=0.25):
    """(left, right): distance from each centreline point along its normal to the first wall
    at road height, within the track width + `reach` m (inf where there is none). Walls well
    inside the track (an overpass, a gantry) are ignored."""
    n_pts = len(cl.xz)
    inf = np.full(n_pts, np.inf)
    if wall_tris is None or len(wall_tris) == 0:
        return inf, inf.copy()
    pts = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        A, B = wall_tris[:, a], wall_tris[:, b]
        L = np.linalg.norm(B - A, axis=1)
        k = np.clip(np.ceil(L / 0.5).astype(int), 1, 2000)
        for kk in np.unique(k):
            sel = k == kk
            t = np.linspace(0, 1, kk + 1)
            pts.append((A[sel, None, :] + (B - A)[sel, None, :] * t[None, :, None]).reshape(-1, 3))
    P = np.concatenate(pts)
    # y squeezed: a wall point counts within ~0.5 m sideways and ~2.5 m up/down of the road
    tree = cKDTree(np.c_[P[:, 0], P[:, 1] * 0.2, P[:, 2]])
    nrm = left_normals(cl.xz, cl.closed)
    out = []
    for sgn, w in ((1.0, cl.w_left), (-1.0, cl.w_right)):
        d = inf.copy()
        todo = np.ones(n_pts, bool)
        for t in np.arange(0.0, float(np.max(w)) + reach + step, step):
            sel = todo & (t <= w + reach) & (t >= 0.5 * w)
            if not sel.any():
                continue
            q = cl.xz[sel] + sgn * t * nrm[sel]
            dist, _ = tree.query(np.c_[q[:, 0], cl.y[sel] * 0.2, q[:, 1]], distance_upper_bound=0.5)
            hit = np.isfinite(dist)
            idx = np.nonzero(sel)[0][hit]
            d[idx] = t
            todo[idx] = False
        # posts and gaps in a barrier: the nearest wall within +-5 m along the track counts
        win = max(1, int(round(5.0 / max(float(np.median(np.linalg.norm(np.diff(cl.xz, axis=0), axis=1))), 0.1))))
        d = ndimage.minimum_filter1d(d, 2 * win + 1, mode="wrap" if cl.closed else "nearest")
        out.append(d)
    return out[0], out[1]


def make_hints(rl, wall_tris=None, mu=1.3, log=print):
    """Returns a list of sections: (name, start_frac, end_frac, {key: value}, comment)."""
    xz, s, v = rl.xz, rl.s, rl.speed
    N = len(xz)
    sp = float(np.median(np.diff(s))) if N > 1 else 1.0
    L = s[-1] + (np.linalg.norm(xz[0] - xz[-1]) if rl.closed else 0.0)
    frac = lambda i: float((s[i % N] / L) % 1.0)            # noqa: E731
    at = lambda i, d: int(round(i + d / sp)) % N if rl.closed else int(np.clip(round(i + d / sp), 0, N - 1))  # noqa: E731
    secs = []

    # AC reads HINT as a multiplier on the corner radius the AI sees (< 1 = it takes the corner
    # slower) and BRAKEHINT as a multiplier on the braking it thinks it has (< 1 = brakes earlier).
    # AC's AI already brakes and corners well from the line itself, so hints are kept for the few
    # places where it really gets it wrong, and kept mild: a hint on every corner makes the AI
    # lift and change down in fast corners it could take flat.

    # 1. brake hints: big stops that are also clearly downhill (the car needs longer to stop,
    #    which the AI does not expect)
    grade = np.gradient(ndimage.gaussian_filter1d(rl.y, 3 / sp, mode="wrap" if rl.closed else "nearest"), sp)
    for i0, i1 in _runs(rl.brake > 0.3, rl.closed, int(10 / sp), int(15 / sp)):
        span = (i1 - i0) % N + 1
        idx = [(i0 + k) % N for k in range(span)]
        look = idx + [at(i1, d) for d in range(1, int(60 / sp))]
        j = look[int(np.argmin(v[look]))]
        v0 = v[[at(i0, -d) for d in (0, 10, 20)]].max()
        drop = (v0 - v[j]) * 3.6
        down = -float(np.mean(grade[idx]))                       # > 0 = downhill
        if drop < 80 or down < 0.02:
            continue
        val = 0.95 if down < 0.04 else 0.92
        secs.append(("BRAKEHINT", frac(at(i0, -20)), frac(i1), {"VALUE": val},
                     f"braking {v0 * 3.6:.0f} -> {v[j] * 3.6:.0f} km/h, {down:.0%} downhill, "
                     f"{s[i0]:.0f} m from the line"))

    # 2. corners over a real crest, near the grip limit: the car goes light while it is already
    #    using most of its grip (vertical acceleration v^2 * d2y/ds2 well below 0)
    y = ndimage.gaussian_filter1d(rl.y, 8 / sp, mode="wrap" if rl.closed else "nearest")
    d2y = np.gradient(np.gradient(y, sp), sp)
    d2y = ndimage.gaussian_filter1d(d2y, 8 / sp, mode="wrap" if rl.closed else "nearest")
    av = v * v * d2y
    lat = v * v * np.abs(rl.curvature)
    near_limit = lat > 0.75 * mu * 9.81
    for i0, i1 in _runs((av < -0.3 * 9.81) & near_limit, rl.closed, int(15 / sp), int(15 / sp)):
        idx = [(i0 + k) % N for k in range((i1 - i0) % N + 1)]
        worst = -av[idx].min() / 9.81                            # g lighter
        val = 0.95 if worst < 0.5 else 0.92
        secs.append(("HINT", frac(at(i0, -10)), frac(at(i1, 5)), {"VALUE": val},
                     f"corner over a crest ({worst:.2f} g lighter at {v[idx].max() * 3.6:.0f} km/h), "
                     f"{s[i0]:.0f} m from the line"))

    # 3. walls close to the track edge
    wp = _wall_points(wall_tris)
    if wp is not None:
        tree = cKDTree(wp)
        n = left_normals(xz, rl.closed)
        # AC's left is our right (mirrored x)
        edge_ac_left = xz - n * rl.side_right[:, None]
        edge_ac_right = xz + n * rl.side_left[:, None]
        dl, _ = tree.query(edge_ac_left, distance_upper_bound=3.0)
        dr, _ = tree.query(edge_ac_right, distance_upper_bound=3.0)
        # DANGER makes the AI cautious on that side. Walls run close to the edge for kilometres
        # on street-style circuits (e.g. Le Mans' Mulsanne), and flagging all of it makes the AI
        # timid into the corners there. It is only flagged where the risk is: a wall close to the
        # OUTSIDE of a corner taken at speed, where running wide hits it.
        close = 1.5
        mode = "wrap" if rl.closed else "nearest"
        k_s = ndimage.gaussian_filter1d(rl.curvature, 3 / sp, mode=mode)
        lat = v * v * np.abs(k_s)
        fast_corner = (lat > 4.0) & (v > 80 / 3.6)                  # > 0.4 g sideways at 80+ km/h
        reach = int(20 / sp)                                         # run wide a bit past the apex
        fast_corner = ndimage.maximum_filter1d(fast_corner.astype(np.uint8), 2 * reach + 1, mode=mode) > 0
        turn = np.sign(ndimage.uniform_filter1d(k_s, 2 * reach + 1, mode=mode))   # > 0 = turning left
        # turning left, the outside is our right = AC's LEFT (mirrored x), and the other way round
        # not while braking: caution there makes the AI brake early into the corner (slow chicanes);
        # running wide into the wall happens on the way out, on the throttle
        fast_corner &= rl.brake < 0.05
        out_ac_left = fast_corner & (turn > 0) & (dl < close)
        out_ac_right = fast_corner & (turn < 0) & (dr < close)
        for i0, i1 in _runs(out_ac_left | out_ac_right, rl.closed, int(10 / sp), int(15 / sp)):
            idx = [(i0 + k) % N for k in range((i1 - i0) % N + 1)]
            side = {}
            for key, d, m_out in (("LEFT", dl, out_ac_left), ("RIGHT", dr, out_ac_right)):
                sel = np.asarray(idx)[m_out[idx]]
                m = d[sel].min() if len(sel) else np.inf
                side[key] = 0.8 if m < 0.5 else 0.6 if m < 1.0 else 0.4 if m < close else 0.0
            where = " and ".join(k.lower() for k in ("LEFT", "RIGHT") if side[k] > 0)
            secs.append(("DANGER", frac(i0), frac(i1), side,
                         f"wall close on the outside ({where}) of a fast corner, "
                         f"{s[i0]:.0f}-{s[i1]:.0f} m from the line"))
    counts = {k: sum(1 for x in secs if x[0] == k) for k in ("BRAKEHINT", "HINT", "DANGER")}
    log(f"ai hints: {counts['BRAKEHINT']} braking zones, {counts['HINT']} crests, {counts['DANGER']} wall zones"
        + ("" if wp is not None else " (no WALL meshes found, so no wall zones)"))
    return secs


def write_hints(path, secs):
    order = {"DANGER": 0, "BRAKEHINT": 1, "HINT": 2}
    secs = sorted(secs, key=lambda x: (order[x[0]], x[1]))
    count = {}
    out = ["; generated by ac_ailine from fast_lane.ai - edit the values to taste",
           "; START / END = fraction of the lap from the start line", ""]
    for name, a, b, vals, comment in secs:
        k = count.get(name, 0)
        count[name] = k + 1
        out.append(f"; {comment}")
        out.append(f"[{name}_{k}]")
        out.append(f"START={a:.4f}")
        out.append(f"END={b:.4f}")
        for key, val in vals.items():
            out.append(f"{key}={val:g}")
        out.append("")
    atomic_write(path, ("\r\n".join(out) + "\r\n").encode("ascii", "replace"))
