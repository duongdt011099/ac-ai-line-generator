"""Pit lane spline (pit_lane.ai) from the pit lane surface (IS_PITLANE=1 meshes).

1. Rasterise the pit surface; keep the connected piece holding the pit boxes (AC_PIT_n).
2. Its two far ends (longest route through the surface) are the pit entry and exit.
   Trace the route between them, staying near the middle of the surface.
3. Shift it towards the track side of the surface: that is the lane cars drive along,
   with the boxes on the other side.
4. Point it in the driving direction, then connect it to the racing line `lead` metres
   before the entry and after the exit, following the actual road (pit entry / exit
   roads are often ordinary road surface).
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from .centerline import cast_rays, left_normals, resample
from .track import SurfaceGrid


def _graph(mask, weight):
    """8-connected graph over True cells; edge cost = step length * mean weight."""
    iz, ix = np.nonzero(mask)
    idx = -np.ones(mask.shape, np.int64)
    idx[iz, ix] = np.arange(len(iz))
    rows, cols, vals = [], [], []
    for dz, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        z2, x2 = iz + dz, ix + dx
        ok = (z2 >= 0) & (z2 < mask.shape[0]) & (x2 >= 0) & (x2 < mask.shape[1])
        a = np.nonzero(ok)[0]
        b = idx[z2[a], x2[a]]
        keep = b >= 0
        a, b = a[keep], b[keep]
        w = np.hypot(dz, dx) * 0.5 * (weight[iz[a], ix[a]] + weight[iz[b], ix[b]])
        rows += [a, b]
        cols += [b, a]
        vals += [w, w]
    n = len(iz)
    g = sparse.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    return g, iz, ix


def _trace(pred, a, b):
    path = [b]
    while path[-1] != a and pred[path[-1]] >= 0:
        path.append(pred[path[-1]])
    return np.array(path[::-1])


def _route(grid, mask, src_xz, dst_xz):
    """Path (xz) through `mask` cells of `grid` from src to dst, keeping to the middle of the road."""
    zz, xx = np.nonzero(mask)
    if len(zz) == 0:
        return None
    z0, z1, x0, x1 = zz.min(), zz.max() + 1, xx.min(), xx.max() + 1
    sub = mask[z0:z1, x0:x1]
    dt = ndimage.distance_transform_edt(sub) * grid.cell
    g, iz, ix = _graph(sub, 1.0 / (dt + 0.3) ** 2)
    tree = cKDTree(np.c_[iz, ix])

    def node(p):
        cx = (p[0] - grid.x0) / grid.cell - 0.5 - x0
        cz = (p[1] - grid.z0) / grid.cell - 0.5 - z0
        d, k = tree.query([cz, cx])
        return int(k), d * grid.cell
    a, da = node(src_xz)
    b, db = node(dst_xz)
    if da > 6 or db > 6:
        return None
    dist, pred = dijkstra(g, indices=a, return_predecessors=True)
    if not np.isfinite(dist[b]):
        return None
    path = _trace(pred, a, b)
    return np.c_[grid.x0 + (ix[path] + x0 + 0.5) * grid.cell, grid.z0 + (iz[path] + z0 + 0.5) * grid.cell]


def _hermite(a, ta, b, tb, step=1.0):
    L = max(np.linalg.norm(b - a), 1e-6)
    m = max(2, int(L / step))
    t = np.linspace(0, 1, m + 1)[1:-1, None]
    h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
    h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
    return h00 * a + h10 * L * ta + h01 * b + h11 * L * tb


def _unit(v):
    return v / max(np.linalg.norm(v), 1e-9)


def pit_surface(pit_tris, boxes, cell=0.5):
    """(grid, mask) of the connected piece of pit surface that holds the pit boxes
    (the largest piece when there are none), or None."""
    pg = SurfaceGrid(pit_tris, cell=cell, close_iters=3, log=lambda *a: None)
    lab, nlab = ndimage.label(pg.occ, structure=np.ones((3, 3)))
    if nlab == 0:
        return None
    sizes = ndimage.sum(np.ones_like(lab), lab, index=np.arange(1, nlab + 1))
    score = np.asarray(sizes, float)
    if len(boxes):
        bix, biz, inside = pg._idx(np.asarray(boxes))
        near = ndimage.maximum_filter(lab, size=int(6 / cell) | 1)  # boxes may sit just off the surface
        counts = np.bincount(near[biz[inside], bix[inside]], minlength=nlab + 1)[1:]
        score = counts * 1e9 + score
    return pg, lab == (int(np.argmax(score)) + 1)


def mid_route(pg, mask):
    """Route between the two far ends of the pit surface, keeping to its middle:
    (xz at ~1 m spacing, smoothed; length in metres)."""
    cell = pg.cell
    zz, xx = np.nonzero(mask)
    z0, z1, x0, x1 = zz.min(), zz.max() + 1, xx.min(), xx.max() + 1
    sub = mask[z0:z1, x0:x1]
    dt = ndimage.distance_transform_edt(sub) * cell
    g_len, iz, ix = _graph(sub, np.ones(sub.shape))
    d0 = dijkstra(g_len, indices=0)
    a = int(np.argmax(np.where(np.isfinite(d0), d0, -1)))
    da = dijkstra(g_len, indices=a)
    b = int(np.argmax(np.where(np.isfinite(da), da, -1)))
    length = da[b] * cell
    g_mid, _, _ = _graph(sub, 1.0 / (dt + 0.3) ** 2)
    _, pred = dijkstra(g_mid, indices=a, return_predecessors=True)
    path = _trace(pred, a, b)
    xz = np.c_[pg.x0 + (ix[path] + x0 + 0.5) * cell, pg.z0 + (iz[path] + z0 + 0.5) * cell]
    if len(xz) < 3:
        return xz, length
    xz = ndimage.gaussian_filter1d(resample(xz, 1.0, False)[0], 6, axis=0, mode="nearest")
    return resample(xz, 1.0, False)[0], length


def build_pit_lane(pit_tris, dummies, line_xz, line_y, closed, road_tris=None, lead=200.0,
                   lane_from_edge=2.5, cell=0.5, wall_tris=None, wall_clear=2.5, log=print):
    """Returns (xz, y) of the pit lane spline at ~1 m spacing, or None."""
    if pit_tris is None or len(pit_tris) == 0:
        log("pit lane: no pit lane surface (IS_PITLANE=1) found - pit_lane.ai not generated")
        return None
    boxes = np.array([m[3, [0, 2]] for k, m in dummies.items() if k.upper().startswith("AC_PIT_")])
    found = pit_surface(pit_tris, boxes, cell)
    if found is None:
        log("pit lane: pit surface is empty - pit_lane.ai not generated")
        return None
    pg, mask = found
    xz, length = mid_route(pg, mask)
    if length < 50:
        log(f"pit lane: pit surface too short ({length:.0f} m) - pit_lane.ai not generated")
        return None

    # driving direction from the racing line
    tree = cKDTree(line_xz)
    _, j = tree.query(xz)
    lt = np.gradient(line_xz, axis=0)
    if np.mean(np.einsum("ij,ij->i", lt[j], np.gradient(xz, axis=0))) < 0:
        xz = xz[::-1]
        _, j = tree.query(xz)

    # shift towards the track side of the pit surface (the driving lane)
    hint = line_y[j]
    h = pg.height(xz, hint)
    n = left_normals(xz, False)
    wl = cast_rays(pg, xz, n, h, 30.0, cell * 0.5)
    wr = cast_rays(pg, xz, -n, h, 30.0, cell * 0.5)
    side = np.sign(np.median(np.einsum("ij,ij->i", line_xz[j] - xz, n))) or 1.0
    w_track, w_other = (wl, wr) if side > 0 else (wr, wl)
    off = np.clip(w_track - lane_from_edge, 0.0, None)
    off = np.minimum(off, np.maximum((w_track + w_other) - lane_from_edge, 0.0))
    off = ndimage.median_filter(off, 61, mode="nearest")
    off = ndimage.gaussian_filter1d(off, 15, mode="nearest")
    k = np.arange(len(xz))
    taper = np.minimum(1.0, np.minimum(k, k[::-1]) / 40.0)
    xz = xz + n * (side * off * taper)[:, None]

    # connect to the racing line before the entry and after the exit
    N = len(line_xz)
    seg = np.linalg.norm(np.diff(line_xz, axis=0), axis=1)
    sp = float(np.median(seg)) if len(seg) else 1.0
    _, i_in = tree.query(xz[0])
    _, i_out = tree.query(xz[-1])
    nlead = int(lead / sp)
    i_a, i_b = i_in - nlead, i_out + nlead
    if closed:
        i_a, i_b = i_a % N, i_b % N
    else:
        i_a, i_b = max(i_a, 0), min(i_b, N - 1)
    route_in = route_out = None
    cg = None
    lo = np.minimum(xz.min(0), np.minimum(line_xz[i_a], line_xz[i_b])) - 60
    hi = np.maximum(xz.max(0), np.maximum(line_xz[i_a], line_xz[i_b])) + 60
    if road_tris is not None and len(road_tris):
        c = road_tris[:, :, [0, 2]].mean(1)
        sel = np.all((c > lo) & (c < hi), axis=1)
        cg = SurfaceGrid(np.concatenate([road_tris[sel], pit_tris]), cell=cell, close_iters=2,
                         log=lambda *a: None)
    walls = None
    if wall_tris is not None and len(wall_tris):
        from .hints import _wall_points
        wp = _wall_points(wall_tris)
        if wp is not None:
            wp = wp[np.all((wp > lo) & (wp < hi), axis=1)]
            walls = cKDTree(wp) if len(wp) else None
    par = _parallel_lane(line_xz, closed, xz, i_a, i_b, cg, walls=walls, clear=wall_clear)
    if par is not None:
        out_xz, how = par
        return _finish(out_xz, tree, line_y, cg, pg, length, boxes, how, log)
    if cg is not None:
        route_in = _route(cg, cg.occ, line_xz[i_a], xz[0])
        route_out = _route(cg, cg.occ, xz[-1], line_xz[i_b])
    parts = []
    if route_in is not None and len(route_in) > 2:
        parts.append(route_in[:-1])
    else:
        route_in = None
        parts.append(_hermite(line_xz[i_a], _unit(lt[i_a]), xz[0], _unit(xz[1] - xz[0])))
    parts.append(xz)
    if route_out is not None and len(route_out) > 2:
        parts.append(route_out[1:])
    else:
        route_out = None
        parts.append(_hermite(xz[-1], _unit(xz[-1] - xz[-2]), line_xz[i_b], _unit(lt[i_b])))
    out_xz = resample(np.vstack(parts), 1.0, False)[0]
    out_xz = ndimage.gaussian_filter1d(out_xz, 4, axis=0, mode="nearest")
    out_xz = resample(out_xz, 1.0, False)[0]
    how = (f"entry {'follows the road' if route_in is not None else 'direct'}, "
           f"exit {'follows the road' if route_out is not None else 'direct'}")
    return _finish(out_xz, tree, line_y, cg, pg, length, boxes, how, log)


def _finish(out_xz, tree, line_y, cg, pg, length, boxes, how, log):
    # heights: pit surface where we are on it, else the road, else the racing line nearby
    _, jj = tree.query(out_xz)
    hint = line_y[jj]
    out_y = cg.height(out_xz, hint) if cg is not None else hint
    on_pit = pg.occupied(out_xz, hint, tol=50.0)
    out_y = np.where(on_pit, pg.height(out_xz, hint), out_y)
    out_y = ndimage.gaussian_filter1d(out_y, 3, mode="nearest")
    log(f"pit lane: {len(out_xz):,} m spline ({length:.0f} m of pit surface, {len(boxes)} pit boxes; {how})")
    return out_xz, out_y


def _parallel_lane(line_xz, closed, pit_xz, i_a, i_b, cg, max_slope=0.12, max_gap=60.0,
                   walls=None, clear=2.5):
    """Pit lane for a pit that runs alongside the track (the usual case): a smooth sideways
    offset from a smoothed copy of the racing line. It leaves the racing line gently, holds
    the lane through the pits and rejoins gently, so the AI never has to swerve.
    Returns (xz, description) or None when the pit is not alongside the line (separate pit
    roads) or the result would leave the road."""
    N = len(line_xz)
    cnt = ((i_b - i_a) % N if closed else i_b - i_a) + 1
    if cnt < 50 or cnt > 0.8 * N:
        return None
    idx = (i_a + np.arange(cnt)) % N
    # smoothed reference: the racing line's own swerves are not copied into the pit lane
    pad = min(200, N // 4)
    ext = (i_a - pad + np.arange(cnt + 2 * pad)) % N if closed else np.clip(i_a - pad + np.arange(cnt + 2 * pad), 0, N - 1)
    ref = ndimage.gaussian_filter1d(line_xz[ext], 40, axis=0, mode="nearest")[pad:pad + cnt]
    nrm = left_normals(ref, False)
    d_line = np.einsum("ij,ij->i", line_xz[idx] - ref, nrm)      # racing line's offset from ref
    # where the pit section is, as offsets from ref
    k, = cKDTree(ref).query(pit_xz)[1:]
    d_pit = np.einsum("ij,ij->i", pit_xz - ref[k], nrm[k])
    tan = np.gradient(ref, axis=0)
    tan /= np.maximum(np.linalg.norm(tan, axis=1), 1e-9)[:, None]
    along = np.einsum("ij,ij->i", pit_xz - ref[k], tan[k])      # off the end of ref -> large
    if np.abs(d_pit).max() > max_gap or np.mean(np.diff(k) >= 0) < 0.95 or np.abs(along).max() > 5.0:
        return None                                   # not alongside the track
    k0, k1 = int(k.min()), int(k.max())
    if k1 - k0 < 30:
        return None
    order = np.argsort(k, kind="stable")
    st = np.arange(k0, k1 + 1)
    hold = np.interp(st, k[order], d_pit[order])
    hold = ndimage.gaussian_filter1d(hold, 10, mode="nearest")
    d = d_line.copy()
    d[k0:k1 + 1] = hold
    # ease in / out: smoothstep from the racing line to the lane, long enough to stay gentle
    for a, b, side in ((0, k0, "in"), (k1, cnt - 1, "out")):
        span = b - a
        dd = hold[0] if side == "in" else hold[-1]
        need = int(np.ceil(1.5 * abs(dd - (d_line[b] if side == "in" else d_line[a])) / max_slope))
        L = int(min(span, max(need, 40)))
        if L < 1:
            continue
        t = np.linspace(0, 1, L + 1)
        sm = t * t * (3 - 2 * t)
        if side == "in":
            seg = slice(b - L, b + 1)
            d[seg] = d_line[seg] * (1 - sm) + dd * sm
        else:
            seg = slice(a, a + L + 1)
            d[seg] = dd * (1 - sm) + d_line[seg] * sm
    d = ndimage.gaussian_filter1d(d, 3, mode="nearest")
    d[0], d[-1] = d_line[0], d_line[-1]
    wall_min = None
    if walls is not None:
        # keep `clear` metres from walls (pit wall, wall ends at the entry / exit): move the
        # lane away from any wall that is closer, then smooth the move so it stays gentle
        for _ in range(4):
            xz = ref + nrm * d[:, None]
            dist, wi = walls.query(xz)
            dw = np.einsum("ij,ij->i", walls.data[wi] - ref, nrm)          # wall's sideways offset
            close = dist < clear
            if not close.any():
                break
            want = np.where(close, (clear - dist + 0.3) * np.sign(d - dw), 0.0)
            push = np.where(np.abs(ndimage.maximum_filter1d(want, 41)) > np.abs(ndimage.minimum_filter1d(want, 41)),
                            ndimage.maximum_filter1d(want, 41), ndimage.minimum_filter1d(want, 41))
            d = d + ndimage.gaussian_filter1d(push, 8, mode="nearest")
            d[0], d[-1] = d_line[0], d_line[-1]
        wall_min = float(walls.query(ref + nrm * d[:, None])[0].min())
    xz = ref + nrm * d[:, None]
    # where the lane is still on the racing line, add back what the sideways offset cannot
    # express (the line's position along ref), so the ends meet it exactly, with no kink
    resid = line_xz[idx] - (ref + nrm * d_line[:, None])
    wgt = ndimage.gaussian_filter1d(np.clip(1.0 - np.abs(d - d_line) / 1.5, 0.0, 1.0), 5, mode="nearest")
    e = np.clip(1.0 - np.minimum(np.arange(cnt), np.arange(cnt)[::-1]) / 40.0, 0.0, 1.0)
    wgt = np.maximum(wgt, e * e * (3 - 2 * e))                 # always meet the line at both ends
    xz = xz + resid * wgt[:, None]
    xz[0], xz[-1] = line_xz[idx[0]], line_xz[idx[-1]]
    slope = np.abs(np.diff(d)) / np.maximum(np.linalg.norm(np.diff(ref, axis=0), axis=1), 1e-6)
    if cg is not None:
        on = cg.occ[cg._idx(xz)[1], cg._idx(xz)[0]] & cg._idx(xz)[2]
        if on.mean() < 0.97:
            return None
    xz = resample(xz, 1.0, False)[0]
    return xz, (f"alongside the track, max sideways slope {slope.max():.2f}"
                + (f", nearest wall {wall_min:.1f} m" if wall_min is not None else ""))

