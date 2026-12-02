"""Use the track's own map (map.png + data/map.ini) as the route.

AC draws map.png from the track's original AI line, so it shows exactly which way
the lap goes: no service roads, old banking, aprons or alternative layouts. Tracing
it gives the route without exploring the road surface or asking about road splits.

map.ini gives pixel = (world + X_OFFSET / Z_OFFSET) / SCALE_FACTOR. When it is
missing, the picture is lined up with the drivable surface automatically.
"""
from __future__ import annotations

import configparser
import os

import numpy as np
from scipy import ndimage

from .centerline import walk
from .track import SurfaceGrid


class MapGrid(SurfaceGrid):
    """The map picture as a flat 'surface grid' (drawn pixels = drivable)."""

    def __init__(self, mask, scale, x_off, z_off):  # noqa: D107 (no rasterising here)
        self.cell = float(scale)
        self.x0 = -float(x_off)
        self.z0 = -float(z_off)
        self.nz, self.nx = mask.shape
        self.occ = mask
        self.hmin = np.where(mask, 0.0, np.inf).astype(np.float32)
        self.hmax = np.where(mask, 0.0, -np.inf).astype(np.float32)


def _find(track, layout, *rel):
    cands = ([os.path.join(track, layout, *rel)] if layout else []) + [os.path.join(track, *rel)]
    return next((p for p in cands if os.path.isfile(p)), None)


def load_map(track, layout):
    """(mask, ini) where mask[row, col] is True on drawn pixels; ini = (scale, x_off, z_off) or None."""
    png = _find(track, layout, "map.png")
    if png is None:
        return None, None, None
    import matplotlib.image as mpimg
    img = mpimg.imread(png)
    if img.ndim == 2:
        a = img
    elif img.shape[2] == 4 and img[..., 3].min() < 0.99:
        a = img[..., 3]
    else:                                   # opaque picture: the line is whatever differs from the corner colour
        rgb = img[..., :3]
        a = np.abs(rgb - rgb[0, 0]).max(axis=2)
    mask = a > 0.3
    ini = None
    p = _find(track, layout, "data", "map.ini")
    if p:
        cp = configparser.ConfigParser(strict=False)
        cp.read(p, encoding="utf-8")
        if cp.has_section("PARAMETERS"):
            q = cp["PARAMETERS"]
            try:
                ini = (float(q.get("SCALE_FACTOR", 1)), float(q["X_OFFSET"]), float(q["Z_OFFSET"]))
            except (KeyError, ValueError):
                ini = None
    return mask, ini, png


def register_map(mask, grid, log=print):
    """Find (scale, x_off, z_off) that puts the drawn map on the drivable surface (no map.ini)."""
    my, mx = np.nonzero(mask)
    gz, gx = np.nonzero(grid.occ[::4, ::4])
    gx = grid.x0 + (gx * 4 + 0.5) * grid.cell
    gz = grid.z0 + (gz * 4 + 0.5) * grid.cell
    # first guess: the map's drawn extent = the road's extent
    s0 = np.mean([(np.ptp(gx)) / max(np.ptp(mx), 1), (np.ptp(gz)) / max(np.ptp(my), 1)])
    occ_small = ndimage.binary_dilation(grid.occ[::4, ::4], iterations=2)
    sub = np.c_[mx, my][:: max(1, len(mx) // 20000)]

    def score(s, ox, oz):
        wx = sub[:, 0] * s - ox
        wz = sub[:, 1] * s - oz
        ix = ((wx - grid.x0) / (grid.cell * 4)).astype(int)
        iz = ((wz - grid.z0) / (grid.cell * 4)).astype(int)
        ok = (ix >= 0) & (ix < occ_small.shape[1]) & (iz >= 0) & (iz < occ_small.shape[0])
        return np.mean(occ_small[iz[ok], ix[ok]]) * ok.mean()

    best = (-1, s0, 0, 0)
    for s in s0 * np.linspace(0.9, 1.1, 21):
        # align bounding-box minimums, then search a small shift
        ox = mx.min() * s - gx.min()
        oz = my.min() * s - gz.min()
        for dx in np.linspace(-30, 30, 13):
            for dz in np.linspace(-30, 30, 13):
                sc = score(s, ox + dx, oz + dz)
                if sc > best[0]:
                    best = (sc, s, ox + dx, oz + dz)
    sc, s, ox, oz = best
    for step in (4.0, 1.0, 0.25):                    # local polish
        for _ in range(20):
            improved = False
            for ds, dx, dz in ((s * 0.002, 0, 0), (-s * 0.002, 0, 0), (0, step, 0), (0, -step, 0), (0, 0, step), (0, 0, -step)):
                v = score(s + ds, ox + dx, oz + dz)
                if v > sc:
                    sc, s, ox, oz, improved = v, s + ds, ox + dx, oz + dz, True
            if not improved:
                break
    log(f"map: no map.ini, lined the picture up with the road (match {sc:.0%}, scale {s:.3f} m/pixel)")
    return (s, ox, oz), sc


def map_route(track, layout, grid, start_xz, start_dir, log=print):
    """Route (xz, closed) traced along map.png, starting at start_xz going start_dir; or None."""
    mask, ini, png = load_map(track, layout)
    if mask is None:
        return None
    if ini is None:
        ini, _ = register_map(mask, grid, log=log)
    scale, xo, zo = ini
    mg = MapGrid(mask, scale, xo, zo)
    # the drawn line is ~DRAWING_SIZE pixels wide; start on it, near the start position
    if not mg.occupied(np.asarray(start_xz, float)[None], 0.0)[0]:
        iz, ix = np.nonzero(mask)
        pts = np.c_[mg.x0 + (ix + 0.5) * mg.cell, mg.z0 + (iz + 0.5) * mg.cell]
        k = int(np.argmin(np.linalg.norm(pts - start_xz, axis=1)))
        if np.linalg.norm(pts[k] - start_xz) > 40:
            log("map: the start position is not on the map's line - not used")
            return None
        start_xz = pts[k]
    name = f"{os.path.basename(os.path.dirname(png))}/{os.path.basename(png)}"
    cl = walk(mg, start_xz, start_dir, 0.0, step=max(1.0, mg.cell), max_width=30 * mg.cell, log=lambda *a: None)
    xz, closed = cl.xz, cl.closed
    if not closed:
        # the step-by-step walk gets lost where the drawn band is wide for the corner
        # (tight hairpins): find the whole loop along the middle of the band instead
        loop = loop_through_mask(mask, mg, np.asarray(start_xz, float), np.asarray(start_dir, float))
        if loop is not None:
            walked = np.linalg.norm(np.diff(xz, axis=0), axis=1).sum()
            log(f"map: the walk along {name} got lost after {walked:,.0f} m - traced it as one loop instead")
            xz, closed = loop, True
    length = np.linalg.norm(np.diff(xz, axis=0), axis=1).sum()
    # the traced route must run along the real road (catches a badly lined-up picture)
    road = ndimage.binary_dilation(grid.occ, iterations=int(np.ceil(4.0 / grid.cell)))
    ix, iz, inside = grid._idx(xz)
    on_road = float(np.mean(road[iz, ix] & inside))
    log(f"map: traced {name}: {length:,.0f} m, {'closed loop' if closed else 'OPEN'}, "
        f"{on_road:.0%} of it on the road")
    if on_road < 0.9 or length < 200:
        log(f"map: {name} does not match the road here - not used")
        return None
    return xz, closed


def far_from_surface(grid, xz, far=3.0):
    """True for route points more than `far` m from any drivable surface (sand, grass, nothing)."""
    ix, iz, inside = grid._idx(np.asarray(xz, float))
    near = ndimage.binary_dilation(grid.occ, iterations=int(np.ceil(far / grid.cell)))
    return ~(near[iz, ix] & inside)


def bridge_off_road(xz, closed, grid, is_far, min_len=10.0, log=print):
    """Where the map's route leaves the racing surface (`grid`) for more than `min_len` m and
    part of that stretch is nowhere near any drivable surface (`is_far`, from
    far_from_surface on the full surface), the picture is older than the model (e.g. a corner
    that was rebuilt): follow the real road there instead, along the cheapest path through the
    middle of the road between the on-road points either side. A map line that only cuts
    across an apron at an apex is left as it is. The rest of the route stays as drawn."""
    from scipy import sparse
    from scipy.sparse.csgraph import dijkstra
    xz = np.asarray(xz, float)
    n = len(xz)
    ix, iz, inside = grid._idx(xz)
    off = ~(grid.occ[iz, ix] & inside)
    if not off.any():
        return xz, 0
    seg = np.linalg.norm(np.diff(xz, axis=0), axis=1)
    step = float(np.median(seg)) or 1.0
    # merge off-road bits that are close together, then keep the long ones
    gap = max(1, int(round(8.0 / step)))
    off = ndimage.binary_closing(off, np.ones(2 * gap + 1, bool)) | off
    if closed and off.all():
        return xz, 0
    lab, nlab = ndimage.label(off)
    if closed and nlab > 1 and off[0] and off[-1]:
        lab[lab == lab[-1]] = lab[0]                      # one run across the start of the loop
    runs = []
    for k in np.unique(lab[lab > 0]):
        idx = np.nonzero(lab == k)[0]
        if closed and idx[0] == 0 and idx[-1] == n - 1 and len(idx) < n:
            cut = int(np.nonzero(np.diff(idx) > 1)[0][0]) + 1
            idx = np.r_[idx[cut:], idx[:cut]]               # in route order across the wrap
        if len(idx) * step >= min_len and is_far[idx].any():
            runs.append(idx)
    if not runs:
        return xz, 0
    out_parts, replaced, keep = [], 0, np.ones(n, bool)
    patches = {}
    for idx in runs:
        pad = max(2, int(round(6.0 / step)))
        a, b = idx[0] - pad, idx[-1] + pad
        if not closed and (a < 0 or b >= n):
            continue
        pa, pb = xz[a % n], xz[b % n]
        # search window around the off-road stretch
        pts = xz[np.arange(a, b + 1) % n]
        lo = pts.min(0) - 80.0
        hi = pts.max(0) + 80.0
        c0 = np.clip(((lo - [grid.x0, grid.z0]) / grid.cell).astype(int), 0, [grid.nx - 1, grid.nz - 1])
        c1 = np.clip(((hi - [grid.x0, grid.z0]) / grid.cell).astype(int) + 1, 1, [grid.nx, grid.nz])
        free = grid.occ[c0[1]:c1[1], c0[0]:c1[0]]
        if free.sum() < 10:
            continue
        edt = ndimage.distance_transform_edt(free) * grid.cell
        cost = 1.0 + 3.0 / (edt + 0.3)
        nz, nx = free.shape
        nid = -np.ones(free.shape, np.int64)
        nid[free] = np.arange(int(free.sum()))
        rows, cols, w = [], [], []
        for dz, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
            A = nid[0:nz - dz, max(0, -dx):nx - max(0, dx)]
            B = nid[dz:nz, max(0, dx):nx - max(0, -dx)]
            CA = cost[0:nz - dz, max(0, -dx):nx - max(0, dx)]
            CB = cost[dz:nz, max(0, dx):nx - max(0, -dx)]
            sel = (A >= 0) & (B >= 0)
            rows.append(A[sel])
            cols.append(B[sel])
            w.append(0.5 * (CA[sel] + CB[sel]) * np.hypot(dz, dx))
        m = int(free.sum())
        G = sparse.csr_matrix((np.concatenate(w), (np.concatenate(rows), np.concatenate(cols))), shape=(m, m))
        cells = np.argwhere(free)
        wxz = np.c_[grid.x0 + (cells[:, 1] + c0[0] + 0.5) * grid.cell, grid.z0 + (cells[:, 0] + c0[1] + 0.5) * grid.cell]
        ka = int(np.argmin(np.linalg.norm(wxz - pa, axis=1)))
        kb = int(np.argmin(np.linalg.norm(wxz - pb, axis=1)))
        if np.linalg.norm(wxz[ka] - pa) > 3 or np.linalg.norm(wxz[kb] - pb) > 3:
            continue
        dist, pred = dijkstra(G, directed=False, indices=ka, return_predecessors=True)
        if not np.isfinite(dist[kb]):
            continue
        path, cur = [], kb
        while cur != ka and cur >= 0:
            path.append(wxz[cur])
            cur = pred[cur]
        path.append(wxz[ka])
        path = np.array(path[::-1])
        # grid steps -> smooth curve: resample at 0.5 m, smooth over ~4 m, keep both ends
        s0 = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
        t0 = np.linspace(0, s0[-1], max(2, int(s0[-1] / 0.5) + 1))
        path = np.c_[np.interp(t0, s0, path[:, 0]), np.interp(t0, s0, path[:, 1])]
        if len(path) > 20:
            sm = ndimage.gaussian_filter1d(path, 8, axis=0, mode="nearest")
            wgt = np.minimum(1.0, np.minimum(t0, t0[-1] - t0) / 6.0)[:, None]   # blend into the ends
            path = path * (1 - wgt) + sm * wgt
        plen = np.linalg.norm(np.diff(path, axis=0), axis=1).sum()
        mlen = np.linalg.norm(np.diff(pts, axis=0), axis=1).sum()
        if plen > 3 * mlen + 50:                           # no sensible way round on the road
            continue
        # resample at the route's spacing, without the two end points (they stay in the route)
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))]
        t = np.arange(step, s[-1] - step * 0.5, step)
        patches[a % n] = (b % n, np.c_[np.interp(t, s, path[:, 0]), np.interp(t, s, path[:, 1])])
        keep[np.arange(a + 1, b) % n] = False
        replaced += 1
        log(f"map: {mlen:,.0f} m of the map's route near (x={pts[len(pts) // 2, 0]:.0f}, "
            f"z={pts[len(pts) // 2, 1]:.0f}) is off the road (the picture differs from the model there) - "
            f"following the road instead ({plen:,.0f} m)")
    if not replaced:
        return xz, 0
    # rebuild the route: kept points, with each patch inserted after its start point
    start = 0
    if closed and not keep[0]:
        start = int(np.nonzero(keep)[0][0])
    for i in np.r_[np.arange(start, n), np.arange(0, start)] if closed else np.arange(n):
        if keep[i]:
            out_parts.append(xz[i:i + 1])
            if i in patches:
                out_parts.append(patches[i][1])
    return np.vstack(out_parts), replaced


def loop_through_mask(mask, mg, start_xz, start_dir, spacing=1.0):
    """The lap drawn on the map as one closed path along the middle of the band, starting at
    start_xz and leaving in start_dir; None when there is none or it takes a short cut.

    A barrier is put across the band just behind the start, then the cheapest path from just
    ahead of the start round to just behind it is found (Dijkstra on the pixels; pixels near
    the band's edge cost more, so the path keeps to the middle)."""
    from scipy import sparse
    from scipy.sparse.csgraph import dijkstra
    d = start_dir / max(np.linalg.norm(start_dir), 1e-9)
    nrm = np.array([-d[1], d[0]])
    edt = ndimage.distance_transform_edt(mask)
    half = float(np.percentile(edt[edt > 0], 98))             # half the band width, in pixels
    to_px = lambda p: (np.asarray(p) - [mg.x0, mg.z0]) / mg.cell - 0.5   # world -> (col, row)
    c0 = to_px(start_xz)
    free = mask.copy()
    # barrier: a few pixels thick, across the whole band, through the start
    for t in np.arange(-3 * half - 3, 3 * half + 3, 0.4):
        for b in (-1.0, -0.5, 0.0):
            q = np.round(c0 + nrm * t + d * b).astype(int)
            if 0 <= q[1] < mask.shape[0] and 0 <= q[0] < mask.shape[1]:
                free[q[1], q[0]] = False
    nz, nx = free.shape
    idx = -np.ones(free.shape, np.int64)
    idx[free] = np.arange(int(free.sum()))
    cost = 1.0 + 4.0 / (edt + 0.5)
    rows, cols, w = [], [], []
    for dz, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        A = idx[0:nz - dz, max(0, -dx):nx - max(0, dx)]
        B = idx[dz:nz, max(0, dx):nx - max(0, -dx)]
        CA = cost[0:nz - dz, max(0, -dx):nx - max(0, dx)]
        CB = cost[dz:nz, max(0, dx):nx - max(0, -dx)]
        sel = (A >= 0) & (B >= 0)
        rows.append(A[sel])
        cols.append(B[sel])
        w.append(0.5 * (CA[sel] + CB[sel]) * np.hypot(dz, dx))
    n = int(free.sum())
    G = sparse.csr_matrix((np.concatenate(w), (np.concatenate(rows), np.concatenate(cols))), shape=(n, n))
    flat = np.argwhere(free)                                 # (row, col) per node

    def node(c):
        k = int(np.argmin(np.hypot(flat[:, 1] - c[0], flat[:, 0] - c[1])))
        return k if np.hypot(flat[k, 1] - c[0], flat[k, 0] - c[1]) < half + 3 else None

    src, dst = node(c0 + d * 3), node(c0 - d * 4)
    if src is None or dst is None:
        return None
    dist, pred = dijkstra(G, directed=False, indices=src, return_predecessors=True)
    if not np.isfinite(dist[dst]):
        return None
    path, cur = [], dst
    while cur != src and cur >= 0:
        path.append(flat[cur])
        cur = pred[cur]
    path.append(flat[src])
    path = np.array(path[::-1], float)
    xz = np.c_[mg.x0 + (path[:, 1] + 0.5) * mg.cell, mg.z0 + (path[:, 0] + 0.5) * mg.cell]
    xz = ndimage.gaussian_filter1d(xz, 3, axis=0, mode="wrap")
    seg = np.linalg.norm(np.diff(xz, axis=0), axis=1)
    length = seg.sum()
    # a short cut (e.g. across a crossover) leaves much of the drawn band unused:
    # the band's area / its width is about the length of the drawn lap
    drawn = mask.sum() * mg.cell ** 2 / (2 * half * mg.cell)
    if length < 0.8 * drawn:
        return None
    s = np.r_[0, np.cumsum(seg)]
    t = np.arange(0, length, spacing)
    return np.c_[np.interp(t, s, xz[:, 0]), np.interp(t, s, xz[:, 1])]


class MapOverlay:
    """map.png lined up with the world, for drawing under the junction views and for
    checking which branch of a road split the track's own line takes."""

    def __init__(self, mask, scale, x_off, z_off, name):
        self.mask = mask
        self.grid = MapGrid(mask, scale, x_off, z_off)
        g = self.grid
        self.extent = (g.x0, g.x0 + g.nx * g.cell, g.z0, g.z0 + g.nz * g.cell)   # imshow, origin="lower"
        self.name = name
        # a little slack: the drawn line is thin compared to a wide road
        self._near = ndimage.binary_dilation(mask, iterations=max(1, int(round(3.0 / g.cell))))

    def coverage(self, xz):
        """Fraction of the points xz (k,2) that lie on the map's line."""
        xz = np.asarray(xz, float)
        if len(xz) == 0:
            return float("nan")
        ix, iz, inside = self.grid._idx(xz)
        return float(np.mean(self._near[iz, ix] & inside))

    def draw(self, ax, color=(0.1, 0.75, 0.2), alpha=0.55, zorder=1.5):
        rgba = np.zeros(self.mask.shape + (4,), np.float32)
        rgba[self.mask] = (*color, alpha)
        ax.imshow(rgba, extent=self.extent, origin="lower", interpolation="nearest",
                  zorder=zorder, aspect="equal")


def map_overlay(track, layout, grid, log=print):
    """map.png as a MapOverlay, or None when there is none or it does not line up with the road."""
    try:
        mask, ini, png = load_map(track, layout)
    except Exception as e:  # unreadable picture: just go without it
        log(f"map: could not read map.png ({e})")
        return None
    if mask is None or not mask.any():
        return None
    if ini is None:
        ini, _ = register_map(mask, grid, log=log)
    ov = MapOverlay(mask, *ini, name=f"{os.path.basename(os.path.dirname(png))}/{os.path.basename(png)}")
    # check the picture really sits on the road before showing it as a guide
    iz, ix = np.nonzero(mask)
    sub = slice(None, None, max(1, len(ix) // 20000))
    pts = np.c_[ov.grid.x0 + (ix[sub] + 0.5) * ov.grid.cell, ov.grid.z0 + (iz[sub] + 0.5) * ov.grid.cell]
    road = ndimage.binary_dilation(grid.occ, iterations=int(np.ceil(4.0 / grid.cell)))
    gx, gz, inside = grid._idx(pts)
    on_road = float(np.mean(road[gz, gx] & inside))
    if on_road < 0.7:
        log(f"map: {ov.name} does not line up with the road ({on_road:.0%}) - not shown at the road splits")
        return None
    return ov
