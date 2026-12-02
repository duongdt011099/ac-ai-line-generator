"""Trace the track centreline and edge widths by "walking" the drivable grid."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .track import SurfaceGrid


@dataclass
class Centerline:
    xz: np.ndarray       # (N,2)
    y: np.ndarray        # (N,)
    w_left: np.ndarray   # distance to edge along +normal
    w_right: np.ndarray  # distance to edge along -normal
    closed: bool

    @property
    def normals(self):
        return left_normals(self.xz, self.closed)


def tangents(xz: np.ndarray, closed: bool) -> np.ndarray:
    if closed:
        t = np.roll(xz, -1, 0) - np.roll(xz, 1, 0)
    else:
        t = np.gradient(xz, axis=0)
    return t / np.linalg.norm(t, axis=1, keepdims=True).clip(1e-9)


def left_normals(xz: np.ndarray, closed: bool) -> np.ndarray:
    t = tangents(xz, closed)
    return np.c_[-t[:, 1], t[:, 0]]


def cast_rays(grid: SurfaceGrid, origins, dirs, h, max_dist: float, step: float):
    """Distance from each origin along dir until the drivable surface ends."""
    ts = np.arange(step, max_dist + step, step)
    pts = origins[:, None, :] + ts[None, :, None] * dirs[:, None, :]
    hh = np.asarray(h, float).reshape(-1, 1) if np.ndim(h) else h
    occ = grid.occupied(pts, hh)
    first_free = np.argmax(~occ, axis=1)
    all_occ = occ.all(axis=1)
    d = ts[first_free] - step * 0.5
    d[first_free == 0] = 0.0
    d[all_occ] = max_dist
    kerb = getattr(grid, "kerb", None)
    if kerb is not None:
        # the first kerb the ray crosses is the edge of the track (plus kerb_reach m onto it)
        ix, iz, inside = grid._idx(pts)
        hit = kerb[iz, ix] & inside & occ & (ts[None, :] > 2.0)
        has = hit.any(axis=1)
        k0 = np.argmax(hit, axis=1)
        lim = ts[k0] - step * 0.5 + grid.kerb_reach
        d = np.where(has, np.minimum(d, lim), d)
    return d


def resample(xz: np.ndarray, spacing: float, closed: bool, *extra):
    pts = np.vstack([xz, xz[:1]]) if closed else xz
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.r_[0, np.cumsum(seg)]
    n = max(4, int(round(s[-1] / spacing)))
    snew = np.linspace(0, s[-1], n, endpoint=not closed)
    out = [np.c_[np.interp(snew, s, pts[:, 0]), np.interp(snew, s, pts[:, 1])]]
    for e in extra:
        ee = np.r_[e, e[:1]] if closed else e
        out.append(np.interp(snew, s, ee))
    return out


def walk(grid: SurfaceGrid, start_xz, start_dir, start_y, step: float = 1.0,
         max_width: float = 40.0, max_len: float = 40000.0, log=print) -> Centerline:
    p = np.asarray(start_xz, float)
    d = np.asarray(start_dir, float)
    d /= np.linalg.norm(d)
    h = float(grid.height(p[None], start_y)[0])
    ray_step = grid.cell * 0.5
    centers, heights, wl, wr = [], [], [], []
    prev_l = prev_r = None
    travelled = 0.0
    closed = False
    c0 = d0 = None
    lost = 0
    for _ in range(int(max_len / step)):
        n = np.array([-d[1], d[0]])
        if not grid.occupied(p[None], h)[0]:
            # try to recover sideways
            off = np.arange(-6, 6.01, ray_step)
            cand = p[None] + off[:, None] * n[None]
            ok = grid.occupied(cand, h)
            if not ok.any():
                lost += 1
                if lost > 3:
                    break
                p = p + d * step
                continue
            p = cand[np.argmin(np.where(ok, np.abs(off), 1e9))]
        lost = 0
        a, b = cast_rays(grid, np.stack([p, p]), np.stack([n, -n]), h, max_width, ray_step)
        # junctions (pit entry/exit, run-off): don't let one side jump outward
        if prev_l is not None:
            if a > prev_l * 1.5 + 1.5:
                a = prev_l
            if b > prev_r * 1.5 + 1.5:
                b = prev_r
        c = p + n * (a - b) * 0.5
        h = float(grid.height(c[None], h)[0])
        if centers:
            mv = c - centers[-1]
            L = np.linalg.norm(mv)
            # follow the road's direction, but only from moves that go mostly forward:
            # a big sideways re-centring (e.g. starting from a grid slot near the edge)
            # must not turn the heading, or the walk can spin round and go backwards
            if L > 1e-6 and np.dot(mv / L, d) > 0.7:
                d = 0.6 * d + 0.4 * (mv / L)
                d /= np.linalg.norm(d)
            travelled += L
        else:
            c0, d0 = c.copy(), d.copy()
        centers.append(c)
        heights.append(h)
        wl.append(a)
        wr.append(b)
        prev_l, prev_r = 0.8 * (prev_l if prev_l is not None else a) + 0.2 * a, \
                         0.8 * (prev_r if prev_r is not None else b) + 0.2 * b
        if travelled > 200 and np.linalg.norm(c - c0) < 2.5 * step and np.dot(d, d0) > 0.3:
            closed = True
            break
        p = c + d * step
    if len(centers) < 20:
        raise SystemExit("ERROR: could not follow the track from the start position.\n"
                         "  - check the --layout name and that the drivable surface keys above look right\n"
                         "  - or give the path yourself: --follow <any existing fast_lane.ai>, or --start x,y,z --dir dx,dz")
    log(f"walk: {travelled:,.0f} m, {'closed loop' if closed else 'OPEN (point-to-point or lost)'}")
    return Centerline(np.array(centers), np.array(heights), np.array(wl), np.array(wr), closed)


def snap_to_surface(grid: SurfaceGrid, xz, n, y, reach: float = 20.0):
    """Move points that are off the road sideways (along n) onto the nearest road.
    A route traced from the map can cut across the inside of a tight corner."""
    off = ~grid.occupied(xz, y)
    if not off.any():
        return xz
    xz = xz.copy()
    steps = np.arange(grid.cell, reach, grid.cell)
    for i in np.nonzero(off)[0]:
        for t in steps:
            hit = None
            for sgn in (1.0, -1.0):
                p = xz[i] + n[i] * (sgn * t)
                if grid.occupied(p[None], y[i])[0]:
                    hit = p
                    break
            if hit is not None:
                xz[i] = hit
                break
    return xz


def _rolling_quantile(v, window: int, q: float, closed: bool):
    """q-quantile of v over a sliding window (in nodes), evaluated every window/8 nodes."""
    n = len(v)
    half = window // 2
    step = max(1, window // 8)
    idx = np.arange(0, n, step)
    vv = np.r_[v[-half:], v, v[:half]] if closed else np.pad(v, half, mode="edge")
    qs = np.array([np.quantile(vv[i:i + window], q) for i in idx])
    return np.interp(np.arange(n), idx, qs, period=n if closed else None)


def _band_on_anchor(xz, n, a, b, anchor_tree, anchor, closed, spacing, window_m=500.0, q=0.3):
    """Where the road is much wider than usual nearby (paved run-off, a plaza, a service
    road alongside), keep only a usual-width band around the anchor route (the line from
    the track's map, which is where the original AI drove). Returns new (a, b)."""
    w = a + b
    k = max(9, int(window_m / spacing))
    typical = _rolling_quantile(w, min(k, len(w) - 1 if closed else len(w)), q, closed)
    cap = typical * 1.25 + 1.0
    wide = w > cap
    if not wide.any():
        return a, b
    _, j = anchor_tree.query(xz)
    o = np.einsum("ij,ij->i", anchor[j] - xz, n)          # anchor's offset from the centre (left +)
    o = np.clip(o, -b, a)
    lo = np.maximum(-b, o - cap / 2)
    hi = np.minimum(a, o + cap / 2)
    # use the full cap width if the band hits one edge
    hi = np.minimum(a, np.maximum(hi, lo + cap))
    lo = np.maximum(-b, np.minimum(lo, hi - cap))
    a2, b2 = np.where(wide, hi, a), np.where(wide, -lo, b)
    return a2, b2


def refine(grid: SurfaceGrid, cl: Centerline, spacing: float = 2.0, smooth_m: float = 8.0,
           passes: int = 3, max_width: float = 40.0,
           junction_window: float = 120.0, anchor: np.ndarray | None = None) -> Centerline:
    """Smooth the walked path and re-measure widths from it. Repeating this
    pulls the path to the true middle of the road.

    Widths are clamped to ~1.15x their running median over `junction_window`
    metres, so pit entries/exits and run-off areas that touch the road do not
    get treated as racing surface.

    anchor: a route known to be on the racing track (traced from map.png). Where the
    paved area is far wider than the road nearby, only a usual-width band around
    the anchor counts as track, so the centre is not pulled into a run-off area."""
    from scipy.spatial import cKDTree
    mode = "wrap" if cl.closed else "nearest"
    k = max(3, int(junction_window / spacing) | 1)
    tree = None
    if anchor is not None:
        anchor = resample(anchor, 0.5, cl.closed)[0]
        tree = cKDTree(anchor)

    def widths(xz, y):
        n = left_normals(xz, cl.closed)
        rs = grid.cell * 0.5
        a = cast_rays(grid, xz, n, y, max_width, rs)
        b = cast_rays(grid, xz, -n, y, max_width, rs)
        if tree is not None:
            a, b = _band_on_anchor(xz, n, a, b, tree, anchor, cl.closed, spacing)
        # robust against junction spikes: clamp to local median
        a = np.minimum(a, ndimage.median_filter(a, k, mode=mode) * 1.15 + 0.5)
        b = np.minimum(b, ndimage.median_filter(b, k, mode=mode) * 1.15 + 0.5)
        return n, a, b

    xz, y = cl.xz, cl.y
    if anchor is not None:          # the map trace is pixel-stepped: smooth it first
        xz, y = resample(xz, spacing, cl.closed, y)
        xz = ndimage.gaussian_filter1d(xz, 5.0 / spacing, axis=0, mode=mode)
    for _ in range(passes):
        xz, y = resample(xz, spacing, cl.closed, y)
        sig = smooth_m / spacing
        xz = ndimage.gaussian_filter1d(xz, sig, axis=0, mode=mode)
        n = left_normals(xz, cl.closed)
        xz = snap_to_surface(grid, xz, n, y)
        n, a, b = widths(xz, y)
        shift = (a - b) * 0.5
        if anchor is not None:      # re-centre smoothly: sudden sideways jumps make knots
            shift = ndimage.gaussian_filter1d(shift, sig, mode=mode)
        xz = xz + n * shift[:, None]
        y = grid.height(xz, y)
    if anchor is not None:
        xz = ndimage.gaussian_filter1d(xz, smooth_m / spacing, axis=0, mode=mode)
        y = grid.height(xz, y)
    n, a, b = widths(xz, y)
    return Centerline(xz, y, a, b, cl.closed)
