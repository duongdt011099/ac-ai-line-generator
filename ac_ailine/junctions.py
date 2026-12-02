"""Detect places where the track splits into two drivable routes and build
both alternatives so the user can choose.

A split shows up in the drivable-surface grid as an "island": a patch of
non-drivable area (grass, gravel, wall) completely enclosed by drivable road.
The circuit's own infield is also enclosed, so an island only counts as a
junction when it is small and the line runs alongside it for only part of the lap.

For each junction, option A is the path the auto-walk took. Option B is
found by cutting A's branch with a "gate" beside the island and finding
the shortest central path through the drivable area around it (Dijkstra on
a 1 m grid). That path is spliced into the lap in place of A's section.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage, sparse
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree

from .centerline import Centerline, cast_rays, left_normals, refine
from .track import SurfaceGrid


@dataclass
class Junction:
    id: int
    center: np.ndarray          # xz of the island centroid
    island_xy: np.ndarray       # (k,2) island cell coordinates (for drawing / tests)
    span: tuple[int, int]       # index range of the base path alongside the island
    alt: Centerline | None = None   # whole-lap path taking the other branch (B)
    suggest: str | None = None      # "A"/"B" when the track's map.png clearly follows one branch
    map_cov: tuple[float, float] | None = None   # share of branch A / B on map.png's line
    where: np.ndarray | None = None  # xz in the middle of where A and B go different ways (see locate)
    radius: float = 60.0             # metres around `where` that show the whole split
    a_split: int = 0                 # first index of A's own part
    b_seg: np.ndarray | None = None  # indices of B's own part (+ some shared road), driving order
    only_a: np.ndarray | None = None       # points on A only / on B only
    only_b: np.ndarray | None = None


# ----------------------------------------------------------------- detection
def find_junctions(grid: SurfaceGrid, cl: Centerline, min_area: float = 40.0,
                   max_extent: float = 600.0, near: float | None = None, log=print) -> list[Junction]:
    occ = grid.occ
    holes = ndimage.binary_fill_holes(occ) & ~occ
    lab, n = ndimage.label(holes)
    if n == 0:
        return []
    cell = grid.cell
    areas = ndimage.sum(holes, lab, index=np.arange(1, n + 1)) * cell * cell
    slices = ndimage.find_objects(lab)
    tree = cKDTree(cl.xz)
    seg = np.linalg.norm(np.diff(cl.xz, axis=0), axis=1)
    lap = seg.sum()
    width = np.median(cl.w_left + cl.w_right)
    near = near if near is not None else max(6.0, 0.9 * width)
    out = []
    for k in np.nonzero(areas >= min_area)[0]:
        sl = slices[k]
        ext = max(sl[0].stop - sl[0].start, sl[1].stop - sl[1].start) * cell
        if ext > max_extent:
            continue
        iz, ix = np.nonzero(lab[sl] == k + 1)
        xs = grid.x0 + (ix + sl[1].start + 0.5) * cell
        zs = grid.z0 + (iz + sl[0].start + 0.5) * cell
        pts = np.c_[xs, zs]
        if len(pts) > 20000:
            pts = pts[np.random.default_rng(0).choice(len(pts), 20000, replace=False)]
        # which path points run alongside this island?
        d, _ = cKDTree(pts).query(cl.xz, distance_upper_bound=near)
        along = np.isfinite(d)
        if along.sum() < 5:
            continue
        if along.sum() * np.mean(seg) > 0.5 * lap:   # line goes all round it -> infield
            continue
        idx = np.nonzero(along)[0]
        span = _contiguous_span(idx, len(cl.xz), cl.closed)
        if span is None:
            continue
        out.append(Junction(len(out) + 1, pts.mean(axis=0), pts, span))
    if out:
        log(f"found {len(out)} place(s) where the road splits")
    return out


def _contiguous_span(idx, n, closed):
    """Single contiguous index run (handles wrap-around). None if fragmented."""
    idx = np.sort(idx)
    gaps = np.diff(idx)
    breaks = np.nonzero(gaps > 15)[0]
    if len(breaks) == 0:
        return int(idx[0]), int(idx[-1])
    if closed and len(breaks) == 1 and idx[0] < 15 and idx[-1] > n - 15:
        b = breaks[0]
        return int(idx[b + 1]), int(idx[b] + n)   # wraps past the end
    # several separate passes (e.g. line passes it twice) -> take the longest run
    runs = np.split(idx, breaks + 1)
    r = max(runs, key=len)
    return int(r[0]), int(r[-1])


# ------------------------------------------------------------- alternative B
def build_alternative(grid: SurfaceGrid, cl: Centerline, j: Junction, max_width: float = 40.0,
                      res: float = 1.0, log=print) -> Centerline | None:
    n = len(cl.xz)
    # roll so the junction is in the middle -> no wrap-around trouble
    mid = ((j.span[0] + j.span[1]) // 2) % n
    shift = n // 2 - mid
    xz = np.roll(cl.xz, shift, 0)
    y = np.roll(cl.y, shift)
    wl, wr = np.roll(cl.w_left, shift), np.roll(cl.w_right, shift)
    s0 = (j.span[0] + shift) % n
    s1 = s0 + (j.span[1] - j.span[0])
    spacing = float(np.mean(np.linalg.norm(np.diff(xz, axis=0), axis=1)))
    pad = int(40 / spacing)
    a, b = max(0, s0 - pad), min(n - 1, s1 + pad)
    m = (s0 + s1) // 2

    # ---- crop the region at `res` m resolution
    lo = np.minimum(xz[a:b + 1].min(0), j.island_xy.min(0)) - 60
    hi = np.maximum(xz[a:b + 1].max(0), j.island_xy.max(0)) + 60
    nx, nz = int((hi[0] - lo[0]) / res) + 1, int((hi[1] - lo[1]) / res) + 1
    gx, gz = np.meshgrid(lo[0] + (np.arange(nx) + 0.5) * res, lo[1] + (np.arange(nz) + 0.5) * res)
    P = np.stack([gx, gz], -1)
    # height hint per cell = height of the nearest path point (roads can drop a lot)
    _, near_i = cKDTree(xz[a:b + 1]).query(P.reshape(-1, 2))
    h = y[a:b + 1][near_i].reshape(P.shape[:2])
    occ = grid.occupied(P, h, tol=4.0)

    # ---- gate across A's branch at the middle of the span
    isl = cKDTree(j.island_xy)
    _, k = isl.query(xz[m])
    p_isl = j.island_xy[k]
    away = xz[m] - p_isl
    away /= max(np.linalg.norm(away), 1e-6)
    edge = cast_rays(grid, xz[m][None], away[None], y[m], max_width, grid.cell * 0.5)[0]
    t = np.arange(-0.5, np.linalg.norm(xz[m] - p_isl) + edge + 2.0, res * 0.4)
    gate = p_isl[None] + (t[:, None] * away[None])
    gi = ((gate - lo) / res).astype(int)
    ok = (gi[:, 0] >= 0) & (gi[:, 0] < nx) & (gi[:, 1] >= 0) & (gi[:, 1] < nz)
    gmask = np.zeros_like(occ)
    gmask[gi[ok, 1], gi[ok, 0]] = True
    gmask = ndimage.binary_dilation(gmask, iterations=2)
    free = occ & ~gmask

    # ---- Dijkstra, preferring the middle of the road
    dist_edge = ndimage.distance_transform_edt(free) * res
    cost = 1.0 + 6.0 / (dist_edge + 0.5)
    idx = -np.ones(free.shape, int)
    idx[free] = np.arange(free.sum())
    rows, cols, w = [], [], []
    for dz, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        A = idx[0:nz - dz, max(0, -dx):nx - max(0, dx)]
        B = idx[dz:nz, max(0, dx):nx - max(0, -dx)]
        CA = cost[0:nz - dz, max(0, -dx):nx - max(0, dx)]
        CB = cost[dz:nz, max(0, dx):nx - max(0, -dx)]
        sel = (A >= 0) & (B >= 0)
        L = res * np.hypot(dz, dx)
        rows.append(A[sel])
        cols.append(B[sel])
        w.append(0.5 * (CA[sel] + CB[sel]) * L)
    G = sparse.csr_matrix((np.concatenate(w), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(free.sum(),) * 2)

    def node(p):
        c = ((p - lo) / res).astype(int)
        cand = np.argwhere(free)
        q = cand[np.argmin(np.hypot(cand[:, 0] - c[1], cand[:, 1] - c[0]))]
        return idx[q[0], q[1]]

    src, dst = node(xz[a]), node(xz[b])
    dist, pred = dijkstra(G, directed=False, indices=src, return_predecessors=True)
    if not np.isfinite(dist[dst]):
        log(f"  junction {j.id}: no alternative route found")
        return None
    path = []
    cur = dst
    flat = np.argwhere(free)
    while cur != src and cur >= 0:
        path.append(flat[cur])
        cur = pred[cur]
    path.append(flat[src])
    path = np.array(path[::-1])
    pxz = np.c_[lo[0] + (path[:, 1] + 0.5) * res, lo[1] + (path[:, 0] + 0.5) * res]
    pxz = ndimage.gaussian_filter1d(pxz, 3, axis=0, mode="nearest")
    pxz[0], pxz[-1] = xz[a], xz[b]

    # must really be on the other side: B path should stay away from A's mid point
    if np.min(np.linalg.norm(pxz - xz[m], axis=1)) < 0.5 * (wl[m] + wr[m]):
        log(f"  junction {j.id}: other branch not reachable, skipped")
        return None

    py = np.interp(np.linspace(0, 1, len(pxz)), [0, 1], [y[a], y[b]])
    new_xz = np.vstack([xz[:a], pxz, xz[b + 1:]])
    new_y = np.r_[y[:a], py, y[b + 1:]]
    seed = Centerline(new_xz, new_y, np.zeros(len(new_xz)), np.zeros(len(new_xz)), cl.closed)
    return refine(grid, seed, spacing=2.0, max_width=max_width)


def apply_choices(grid, cl: Centerline, junctions: list[Junction], choices: str,
                  max_width: float = 40.0, log=print) -> Centerline:
    """Re-build the lap taking branch B at every junction marked 'B'."""
    cur = cl
    for j, ch in zip(junctions, choices):
        if ch != "B" or j.alt is None:
            continue
        # recompute the span on the current path (indices shift after splices)
        jj = find_span_again(cur, j)
        if jj is None:
            continue
        alt = build_alternative(grid, cur, jj, max_width, log=log)
        if alt is not None:
            cur = alt
    return cur


def find_span_again(cl: Centerline, j: Junction):
    width = np.median(cl.w_left + cl.w_right)
    d, _ = cKDTree(j.island_xy).query(cl.xz, distance_upper_bound=max(6.0, 0.9 * width))
    idx = np.nonzero(np.isfinite(d))[0]
    if len(idx) < 5:
        return None
    span = _contiguous_span(idx, len(cl.xz), cl.closed)
    return Junction(j.id, j.center, j.island_xy, span)


# ------------------------------------------------------------ where A and B differ
def locate(cl: Centerline, j: Junction) -> None:
    """Find where A and B really go different ways (that is the junction to show,
    not the middle of the grass island, which can be far away from the split).
    Sets j.where, j.radius, j.a_split (first index of A's own part) and j.b_seg."""
    n = len(cl.xz)
    s0 = j.span[0] % n
    j.where = cl.xz[((j.span[0] + j.span[1]) // 2) % n].copy()
    j.radius = 60.0
    j.a_split = s0
    j.only_a = j.only_b = None
    if j.alt is None:
        return
    width = float(np.median(cl.w_left + cl.w_right))
    apart = max(3.0, 0.5 * width)
    da, _ = cKDTree(j.alt.xz).query(cl.xz)
    db, _ = cKDTree(cl.xz).query(j.alt.xz)
    # B is re-centred after the splice, so it also drifts a few metres from A elsewhere on
    # the lap: keep only the one stretch of each route that runs past this junction's island
    isl = cKDTree(j.island_xy)
    ia = _run_near_island(np.nonzero(da > apart)[0], cl.xz, isl, cl.closed, n)
    ib = _run_near_island(np.nonzero(db > apart)[0], j.alt.xz, isl, j.alt.closed, len(j.alt.xz))
    if ia is None or ib is None or len(ia) < 3 or len(ib) < 3:
        return
    j.only_a, j.only_b = cl.xz[ia], j.alt.xz[ib]
    # mark the middle of the shorter branch: it is on the road, between the fork and where
    # the routes meet again (the middle of both can be out in the grass when one branch
    # is a long loop and the other a short link across it)
    short = j.only_a if len(j.only_a) <= len(j.only_b) else j.only_b
    j.where = short[len(short) // 2].copy()
    pts = np.vstack([short, cl.xz[ia[0]], cl.xz[ia[-1]]])          # + fork and merge points
    j.radius = float(max(40.0, 0.6 * np.ptp(pts, axis=0).max() + 30.0))
    j.a_split = int(ia[0]) % n                # runs are in driving order, so [0] is the fork
    pad = 15                                  # ~30 m of shared road on each side
    m = len(j.alt.xz)
    j.b_seg = np.arange(int(ib[0]) - pad, int(ib[0]) + (int(ib[-1]) - int(ib[0])) % m + pad + 1)
    j.b_seg = j.b_seg % m if j.alt.closed else j.b_seg[(j.b_seg >= 0) & (j.b_seg < m)]


def _run_near_island(idx, xz, isl, closed, n, gap=4, near=15.0):
    """The longest contiguous run of indices (wrapping round a closed lap) that passes the
    island, in driving order. None if there is none."""
    if len(idx) == 0:
        return None
    breaks = np.nonzero(np.diff(idx) > gap)[0]
    runs = np.split(idx, breaks + 1)
    if closed and len(runs) > 1 and runs[0][0] <= gap and runs[-1][-1] >= n - 1 - gap:
        runs = [np.r_[runs[-1], runs[0]]] + runs[1:-1]     # one run across the start line
    runs = [r for r in runs if len(r) >= 3]                # drop specks from B's re-centring
    if not runs:
        return None
    d = [isl.query(xz[r % n])[0].min() for r in runs]
    close = [r for r, dd in zip(runs, d) if dd <= min(d) + near]
    return max(close, key=len) % n


# ------------------------------------------------------------ map suggestion
def suggest_from_map(cl: Centerline, j: Junction, overlay, margin: float = 0.25,
                     on_map: float = 0.8) -> str | None:
    """Compare the parts where A and B differ with the track's map.png line.
    Sets j.map_cov and j.suggest ("A", "B" or None when the map does not tell, e.g. it
    covers neither branch well)."""
    if overlay is None or j.alt is None:
        return None
    if j.only_a is None:
        locate(cl, j)
    if j.only_a is None:
        return None
    ca, cb = overlay.coverage(j.only_a), overlay.coverage(j.only_b)
    j.map_cov = (ca, cb)
    if max(ca, cb) >= on_map:
        # a branch runs on the map's line: that is the track. If both do (a wide band of
        # map over a wide road), either is inside the track; prefer A unless B is clearly better
        j.suggest = "B" if cb - ca > 0.05 else "A"
    elif abs(ca - cb) > margin:
        j.suggest = "A" if ca > cb else "B"
    return j.suggest


# --------------------------------------------------------------- picture
A_COLOR, B_COLOR, MAP_COLOR = "tab:orange", "tab:blue", (0.1, 0.75, 0.2)


def junction_figure_size(n):
    cols = min(3, n)
    rows = int(np.ceil(n / cols))
    return (6 * cols + 7, max(7, 6 * rows))


def _draw_surface(ax, grid: SurfaceGrid, lo, hi, max_px: int):
    """Drivable surface of the box lo..hi (xz) as a grey image (for the saved picture)."""
    i0 = int(np.clip((lo[0] - grid.x0) / grid.cell, 0, grid.nx))
    i1 = int(np.clip((hi[0] - grid.x0) / grid.cell, 0, grid.nx))
    k0 = int(np.clip((lo[1] - grid.z0) / grid.cell, 0, grid.nz))
    k1 = int(np.clip((hi[1] - grid.z0) / grid.cell, 0, grid.nz))
    i1, k1 = max(i1, i0 + 2), max(k1, k0 + 2)
    step = max(1, int(np.ceil(max(i1 - i0, k1 - k0) / max_px)))
    occ = grid.occ[k0:k1:step, i0:i1:step]
    ext = (grid.x0 + i0 * grid.cell, grid.x0 + (i0 + occ.shape[1] * step) * grid.cell,
           grid.z0 + k0 * grid.cell, grid.z0 + (k0 + occ.shape[0] * step) * grid.cell)
    ax.imshow(np.where(occ, 0.78, 1.0), cmap="gray", vmin=0, vmax=1, origin="lower", extent=ext,
              interpolation="nearest", zorder=0)


def _where(j):
    return getattr(j, "where", None) if getattr(j, "where", None) is not None else j.center


def _map_note(j: Junction) -> str:
    if j.map_cov is None:
        return ""
    ca, cb = j.map_cov
    pick = f"map says {j.suggest}" if j.suggest else "map unclear"
    return f"\n{pick}  (on map: A {ca:.0%}, B {cb:.0%})"


def _draw_routes(ax, cl, junctions, lw_a, lw_b, whole_b=False, arrow="k"):
    """A as one line; for each junction only B's own part (plus a bit of shared road)."""
    ax.plot(*cl.xz.T, color=A_COLOR, lw=lw_a, zorder=2, solid_capstyle="butt")
    n = len(cl.xz)
    for j in junctions:
        if j.alt is None:
            continue
        if whole_b:
            seg = j.alt.xz
        elif getattr(j, "b_seg", None) is not None:
            seg = j.alt.xz[j.b_seg]
        else:                     # B's own part not found: just the stretch past the island
            seg = j.alt.xz[np.isfinite(cKDTree(j.island_xy).query(j.alt.xz, distance_upper_bound=30.0)[0])]
        ax.plot(*seg.T, color=B_COLOR, lw=lw_b, ls="--", zorder=2.1)
        # driving-direction arrow on A, just before the split
        a1 = getattr(j, "a_split", j.span[0]) % n
        ax.annotate("", xy=cl.xz[a1], xytext=cl.xz[(a1 - 6) % n], zorder=3,
                    arrowprops=dict(arrowstyle="-|>", color=arrow, lw=1.5, mutation_scale=18))


def draw_junction_map(fig, cl: Centerline, junctions: list[Junction], overlay=None, surface=None):
    """The whole track with every split marked, for the fast zoomable viewer (viewer.MapViewer).
    surface(ax) draws the road underneath. Returns the Axes."""
    ax = fig.add_subplot(111)
    if surface is not None:
        surface(ax)
    if overlay is not None:
        overlay.draw(ax, alpha=0.5)
    _draw_routes(ax, cl, junctions, lw_a=2.2, lw_b=2.2, arrow="white")   # drawn on the dark viewer
    for j in junctions:
        w = _where(j)
        ax.plot(*w, "o", ms=26, mfc="none", mec="#ff4d4d", mew=2, zorder=4)
        ax.annotate(str(j.id), w, xytext=(15, 12), textcoords="offset points", fontsize=15,
                    color="#ff4d4d", weight="bold", zorder=4)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.invert_yaxis()
    return ax


def draw_junctions(fig, grid: SurfaceGrid, cl: Centerline, junctions: list[Junction], overlay=None):
    """Overview + one close-up per junction onto a matplotlib Figure (the saved junctions.png).
    overlay (trackmap.MapOverlay): the track's map.png, drawn in green under the lines."""
    k = len(junctions)
    cols = min(3, k)
    rows = int(np.ceil(k / cols))
    gs = fig.add_gridspec(rows, cols + 1, width_ratios=[1.4] + [1] * cols)
    ax0 = fig.add_subplot(gs[:, 0])
    _draw_surface(ax0, grid, (grid.x0, grid.z0), (grid.x0 + grid.nx * grid.cell, grid.z0 + grid.nz * grid.cell),
                  1500)
    if overlay is not None:
        overlay.draw(ax0)
    ax0.plot(*cl.xz.T, color=A_COLOR, lw=1, zorder=2)
    for j in junctions:
        w = _where(j)
        ax0.plot(*w, "o", ms=22, mfc="none", mec="red", mew=2, zorder=4)
        ax0.annotate(str(j.id), w, xytext=(14, 14), textcoords="offset points",
                     fontsize=16, color="red", weight="bold", zorder=4)
    ax0.set_aspect("equal")
    ax0.invert_yaxis()  # AC is y-up, so seen from above +Z points down the screen
    ax0.set_title("Overview: places where the road splits"
                  + (f"\ngreen = the track's own map ({overlay.name})" if overlay is not None else ""))
    ax0.set_xticks([])
    ax0.set_yticks([])
    for i, j in enumerate(junctions):
        ax = fig.add_subplot(gs[i // cols, 1 + i % cols])
        c, r = _where(j), getattr(j, "radius", 60.0)
        _draw_surface(ax, grid, (c[0] - r, c[1] - r), (c[0] + r, c[1] + r), 600)
        if overlay is not None:
            overlay.draw(ax, alpha=0.45)
            ax.plot([], [], color=MAP_COLOR, lw=8, alpha=0.45, label="track map")
        _draw_routes(ax, cl, [j], lw_a=3, lw_b=3, whole_b=True)
        ax.plot([], [], color=A_COLOR, lw=3, label="A (auto)")
        if j.alt is not None:
            ax.plot([], [], color=B_COLOR, lw=3, ls="--", label="B (other branch)")
        else:
            ax.text(0.5, 0.05, "B not drivable as a loop", transform=ax.transAxes, ha="center")
        ax.set_xlim(c[0] - r, c[0] + r)
        ax.set_ylim(c[1] + r, c[1] - r)  # +Z down, as seen from above in AC
        ax.set_aspect("equal")
        ax.set_title(f"Junction {j.id}   (x={c[0]:.0f}, z={c[1]:.0f}){_map_note(j)}", fontsize=13, weight="bold")
        ax.legend(loc="upper right")
        ax.set_xticks([])
        ax.set_yticks([])
    fig.tight_layout()


def plot_junctions(grid: SurfaceGrid, cl: Centerline, junctions: list[Junction], path: str, overlay=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=junction_figure_size(len(junctions)), dpi=90)
    draw_junctions(fig, grid, cl, junctions, overlay)
    from .imgsave import save_png
    try:
        return save_png(fig, path)
    finally:
        plt.close(fig)
