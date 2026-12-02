"""Add pit boxes (AC_PIT_n) and starting grid spots (AC_START_n) to a track.

The track's own kn5 files are never changed. New boxes go into a small extra kn5 that holds
only those dummies (ac_ailine_pits.kn5, or ac_ailine_pits_<layout>.kn5), which is added to the
track's models.ini (models_<layout>.ini) so AC loads it with the rest of the track. The pit box
count in ui_track.json is raised to match, so Content Manager allows that many cars.

Placement follows the track's own row of boxes: the new ones continue it at the same spacing,
the same distance from the middle of the pit lane and at the same angle. Grid spots continue
the grid's pattern backwards along the track's fast_lane.ai.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
from dataclasses import dataclass, field

import numpy as np
from scipy.spatial import cKDTree

from .kn5 import Kn5Error, read_kn5
from .track import SurfaceGrid, make_mesh_filter, model_files, surface_keys, _read_ini

PIT, START = "AC_PIT_", "AC_START_"
BACKUP = ".bak-before-pit-editor"   # the track's original file, kept once
MARK = "; made by AC AI Line Generator (pit box editor)\n"   # first line of a models.ini we created
CAR_W, CAR_L = 2.0, 4.6             # footprint drawn on the map, metres


def our_kn5(layout: str | None) -> str:
    return f"ac_ailine_pits_{layout}.kn5" if layout else "ac_ailine_pits.kn5"


def models_ini(track: str, layout: str | None) -> str:
    return os.path.join(track, f"models_{layout}.ini" if layout else "models.ini")


def ui_track_json(track: str, layout: str | None) -> str:
    return os.path.join(track, "ui", layout, "ui_track.json") if layout else os.path.join(track, "ui", "ui_track.json")


def heading(M) -> float:
    """Yaw (radians, in the xz plane) of a dummy's facing direction (its local Z)."""
    return float(np.arctan2(M[2, 2], M[2, 0]))


def with_pose(M_ref, x, y, z, yaw):
    """Copy of the 4x4 dummy matrix M_ref turned about the vertical to face yaw, moved to (x,y,z)."""
    d = yaw - heading(M_ref)
    c, s = np.cos(d), np.sin(d)
    M = np.array(M_ref, float).copy()
    for r in range(3):                     # rotate every axis of the frame in the xz plane
        vx, vz = M[r, 0], M[r, 2]
        M[r, 0], M[r, 2] = c * vx - s * vz, s * vx + c * vz
    M[3, :3] = (x, y, z)
    return M


def default_frame(yaw=0.0):
    M = np.eye(4)
    M[2, [0, 2]] = np.cos(yaw), np.sin(yaw)
    M[0, [0, 2]] = np.sin(yaw), -np.cos(yaw)
    return M


def _wrap(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


def _circ_median(a):
    a = np.asarray(a, float)
    m = np.arctan2(np.sin(a).mean(), np.cos(a).mean())
    return float(m + np.median(_wrap(a - m)))


# ------------------------------------------------------------------ reference line
class RefLine:
    """A polyline to measure positions against: s along it, d sideways (left positive)."""

    def __init__(self, xz, y, closed=False, step=0.5):
        xz = np.asarray(xz, float)
        y = np.asarray(y, float)
        pts = np.vstack([xz, xz[:1]]) if closed else xz
        ys = np.r_[y, y[:1]] if closed else y
        seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        s = np.r_[0, np.cumsum(seg)]
        self.length = float(s[-1])
        self.closed = closed
        n = max(2, int(self.length / step) + 1)
        self.s = np.linspace(0, self.length, n)
        self.xz = np.c_[np.interp(self.s, s, pts[:, 0]), np.interp(self.s, s, pts[:, 1])]
        self.y = np.interp(self.s, s, ys)
        t = np.gradient(self.xz, axis=0)
        self.t = t / np.maximum(np.linalg.norm(t, axis=1), 1e-9)[:, None]
        self.n = np.c_[-self.t[:, 1], self.t[:, 0]]
        self.tree = cKDTree(self.xz)

    def project(self, p):
        p = np.atleast_2d(np.asarray(p, float))
        _, i = self.tree.query(p)
        rel = p - self.xz[i]
        s = self.s[i] + np.einsum("ij,ij->i", rel, self.t[i])
        d = np.einsum("ij,ij->i", rel, self.n[i])
        return s, d

    def _i(self, s):
        s = np.asarray(s, float)
        if self.closed:
            s = s % self.length
        return np.clip(np.round(s / (self.s[1] - self.s[0])).astype(int), 0, len(self.s) - 1), s

    def inside(self, s, margin=0.0):
        if self.closed:
            return np.ones(np.shape(s), bool)
        s = np.asarray(s, float)
        return (s >= margin) & (s <= self.length - margin)

    def at(self, s, d):
        """(xz, y, tangent yaw) at distance s along, d to the left."""
        i, s = self._i(s)
        sx = np.interp(s, self.s, self.xz[:, 0])
        sz = np.interp(s, self.s, self.xz[:, 1])
        xz = np.c_[sx, sz] + self.n[i] * np.asarray(d, float)[..., None]
        return xz, self.y[i], np.arctan2(self.t[i, 1], self.t[i, 0])


def _line_through(P, y, extend=400.0, axis=None):
    """Straight RefLine through points P (fallback when there is no surface to follow)."""
    c = P.mean(0)
    if axis is None:
        axis = np.linalg.svd(P - c, full_matrices=False)[2][0] if len(P) > 1 else np.array([1.0, 0.0])
    t = (P - c) @ axis
    a, b = c + axis * (t.min() - extend), c + axis * (t.max() + extend)
    return RefLine(np.array([a, b]), np.array([y, y]), False)


# ------------------------------------------------------------------ scene
@dataclass
class Slot:
    kind: str            # PIT or START
    M: np.ndarray        # 4x4 world matrix
    added: bool          # True = ours (editable), False = the track's own
    index: int = -1      # number in the track's own name, -1 for added ones
    src: str = ""        # kn5 it is in
    offset: int = -1     # file offset of its local matrix in src
    parent: np.ndarray | None = None   # world matrix of its parent node

    @property
    def xz(self):
        return self.M[3, [0, 2]]

    @property
    def yaw(self):
        return heading(self.M)


@dataclass
class Scene:
    track: str
    layout: str | None
    road: SurfaceGrid | None = None
    pit: SurfaceGrid | None = None
    pit_mask: np.ndarray | None = None
    fast_lane: RefLine | None = None
    slots: list[Slot] = field(default_factory=list)
    has_ours: bool = False
    models: list[str] = field(default_factory=list)

    def own(self, kind):
        return [b for b in self.slots if b.kind == kind and not b.added]

    def added(self, kind):
        return [b for b in self.slots if b.kind == kind and b.added]


def load_scene(track: str, layout: str | None, log=print) -> Scene:
    """Read the track's surfaces, pit boxes and grid spots (ours marked as added)."""
    sc = Scene(track, layout)
    files = model_files(track, layout)
    if not files:
        raise FileNotFoundError(f"no .kn5 found in {track}")
    sc.models = files
    valid, all_keys, pit_keys = surface_keys(track, layout, True)
    road_f = make_mesh_filter(valid, all_keys)
    pit_f = make_mesh_filter(pit_keys, all_keys)
    road, pit = [], []
    ours = our_kn5(layout).lower()
    for fn in files:
        mine = os.path.basename(fn).lower() == ours
        sc.has_ours |= mine
        try:
            m = read_kn5(fn, lambda n: road_f(n) or pit_f(n))
        except Kn5Error as e:
            log(f"  ! skipped {os.path.basename(fn)}: {e}")
            continue
        for mesh in m.meshes:
            (pit if pit_f(mesh.name) else road).append(mesh.vertices[mesh.indices])
        for name, M in m.dummies.items():
            u = name.upper()
            for kind in (PIT, START):
                if u.startswith(kind) and u[len(kind):].isdigit():
                    off, parent = m.dummy_at.get(name, (-1, None))
                    sc.slots.append(Slot(kind, np.array(M, float), mine, -1 if mine else int(u[len(kind):]),
                                         fn, off, parent))
        log(f"  {os.path.basename(fn)}: {len(m.meshes)} surface meshes, {len(m.dummies)} dummies")
    if road:
        tris = np.concatenate(road)
        span = np.ptp(tris[:, :, [0, 2]].reshape(-1, 2), axis=0).max()
        sc.road = SurfaceGrid(tris, cell=max(0.5, span / 6000), close_iters=1, log=lambda *a: None)
    if pit:
        from .pit import pit_surface
        boxes = np.array([b.xz for b in sc.slots if b.kind == PIT]).reshape(-1, 2)
        found = pit_surface(np.concatenate(pit), boxes, cell=0.4)
        if found is not None:
            sc.pit, sc.pit_mask = found
    base = os.path.join(track, layout) if layout else track
    fl = os.path.join(base, "ai", "fast_lane.ai")
    if os.path.isfile(fl):
        try:
            from .aifile import read_ai
            xyz = read_ai(fl)["xyz"]
            closed = np.linalg.norm(xyz[0, [0, 2]] - xyz[-1, [0, 2]]) < 30
            sc.fast_lane = RefLine(xyz[:, [0, 2]], xyz[:, 1], closed, step=1.0)
        except Exception as e:  # pragma: no cover
            log(f"  ! could not read {fl}: {e}")
    sc.slots.sort(key=lambda b: (b.kind, b.added, b.index))
    log(f"{len(sc.own(PIT))} pit boxes and {len(sc.own(START))} grid spots in the track"
        + (f", {len(sc.added(PIT))} boxes and {len(sc.added(START))} grid spots added before" if sc.has_ours else ""))
    return sc


# ------------------------------------------------------------------ rows
class Row:
    """The pattern of a row of slots measured along a reference line: where the next one goes."""

    def __init__(self, ref: RefLine, slots: list[Slot], spacing=8.0, period=1, ground=None):
        self.ref, self.ground = ref, ground
        self.valid = None      # valid(s, xz) -> may a new slot go here
        own = [b for b in slots if not b.added]
        self.own = own
        P = np.array([b.xz for b in own]).reshape(-1, 2)
        if len(own):
            s, d = ref.project(P)
            if ref.closed:   # keep the row together across the start of a closed line
                s = s[0] + _wrap((s - s[0]) / ref.length * 2 * np.pi) * ref.length / (2 * np.pi)
            _, _, tyaw = ref.at(s, 0 * s)
            rel = _wrap(np.array([b.yaw for b in own]) - tyaw)
            gy = self._ground(P, np.array([b.M[3, 1] for b in own]))
            self.s, self.d, self.rel = s, d, rel
            self.dy = float(np.median(np.array([b.M[3, 1] for b in own]) - gy))
            self.M_ref = own[0].M
        else:
            self.s = self.d = self.rel = np.zeros(0)
            self.dy = 0.3
            self.M_ref = default_frame()
        self.period = period if len(own) >= 2 * period else 1
        ds = np.diff(self.s) if len(self.s) > 1 else np.zeros(0)
        if len(ds):
            step = np.diff(self.s[::self.period]) if self.period > 1 and len(self.s) > self.period else ds
            self.step = float(np.median(step))
            if abs(self.step) < 2.0:
                self.step = spacing * (np.sign(self.step) or 1.0)
        else:
            self.step = spacing
        # how close two slots may be: a bit less than the gap between the track's own ones
        self.gap = abs(self.step)
        if len(P) >= 2:
            nn = cKDTree(P).query(P, k=2)[0][:, 1]
            self.gap = float(np.median(nn))
        self.d_row = float(np.median(self.d)) if len(self.d) else 0.0
        self.rel_row = _circ_median(self.rel) if len(self.rel) else 0.0

    def _ground(self, xz, hint):
        if self.ground is None:
            return np.asarray(hint, float)
        return self.ground.height(np.atleast_2d(xz), hint)

    def pose(self, s, d, rel):
        """4x4 matrix of a slot at (s, d) along the reference, turned rel from its direction."""
        xz, y, tyaw = self.ref.at(np.atleast_1d(s), np.atleast_1d(d))
        gy = self._ground(xz, y)
        return with_pose(self.M_ref, xz[0, 0], float(gy[0]) + self.dy, xz[0, 1], float(tyaw[0] + rel))

    def snap(self, xz, keep_side=False):
        """Pose for a slot dropped at xz: lined up with the row (same distance from the lane, same angle)."""
        s, d = self.ref.project(xz)
        return self.pose(s[0], d[0] if keep_side else self.d_row, self.rel_row)

    def free(self, xz, yaw):
        s, _ = self.ref.project(xz)
        _, y, _ = self.ref.at(s, 0 * s)
        gy = self._ground(np.atleast_2d(xz), y)
        return with_pose(self.M_ref, xz[0], float(gy[0]) + self.dy, xz[1], yaw)

    def next_poses(self, n, taken, clear=None, margin=20.0, valid=None, directions=(1, -1)):
        valid = valid or self.valid
        """Up to n poses continuing the row: after its last slot, then before its first one.
        taken: xz of slots already there (none is placed within `clear` m of one)."""
        clear = clear if clear is not None else 0.75 * self.gap
        out = []
        taken = [np.asarray(t, float) for t in taken]
        k = len(self.s)
        if k == 0:
            return out
        p = self.period
        for direction in directions:
            i = misses = 0
            while len(out) < n and misses < 6 and i < 2000:
                i += 1
                # slot j repeats the pattern of the slot `period` places before it
                if direction > 0:
                    j0 = k - p + ((i - 1) % p)
                    s = self.s[j0] + self.step * ((i - 1) // p + 1)
                else:
                    j0 = (i - 1) % p
                    s = self.s[j0] - self.step * ((i - 1) // p + 1)
                j0 = int(np.clip(j0, 0, k - 1))
                if not self.ref.inside(s, margin):
                    break
                M = self.pose(s, self.d[j0], self.rel[j0])
                xz = M[3, [0, 2]]
                if any(np.linalg.norm(xz - t) < clear for t in taken):
                    continue                      # already a slot there: keep going past it
                if valid is not None and not valid(s, xz):
                    misses += 1
                    continue
                misses = 0
                out.append(M)
                taken.append(xz)
        return out

    def depth(self) -> float:
        """How much room one slot takes across the row (car length/width turned by its angle)."""
        r = self.rel_row
        return float(abs(np.sin(r)) * CAR_L + abs(np.cos(r)) * CAR_W)

    def side_out(self) -> float:
        """+1 / -1: the side of the reference line the row is on (away from the middle of the lane)."""
        return 1.0 if self.d_row >= 0 else -1.0

    def parallel_poses(self, n, offset, taken, valid=None, clear=None, rows=4, margin=5.0):
        """Up to n poses in a new row next to the track's own one, `offset` m to the side
        (left of the reference line positive). It starts beside slot 0 and follows the row slot by slot
        (same spacing and angle); past the row's end it carries on at the same spacing. If that row is
        full, the next one out (2x offset, ...) is tried."""
        k = len(self.s)
        if k == 0 or n <= 0:
            return []
        clear = clear if clear is not None else min(0.75 * self.gap, 0.8 * abs(offset), 0.8 * CAR_L)
        taken = [np.asarray(t, float) for t in taken]
        order = np.argsort(self.s, kind="stable")
        at0 = int(np.where(order == 0)[0][0])
        fwd, back = order[at0:], order[:at0][::-1]
        step = abs(self.step) or 8.0
        out = []

        def beside(off):                           # beside each of the row's own slots, from slot 0 on
            for j in list(fwd) + list(back):
                if len(out) >= n:
                    return
                self._try(self.s[j], self.d[j] + off, self.rel[j], taken, clear, valid, out, margin)

        def past_end(off, idx, sign):              # past the end of the row, at the same spacing
            misses = 0
            j = idx[-1] if len(idx) else 0
            for i in range(1, 2000):
                if len(out) >= n or misses >= 6:
                    return
                s = self.s[j] + sign * step * i
                if not self.ref.inside(s, margin):
                    return
                got = self._try(s, self.d_row + off, self.rel_row, taken, clear, valid, out, margin)
                misses = 0 if got else misses + 1

        # whole rows beside the track's boxes first (a second click makes a third row), then longer rows
        for r in range(1, rows + 1):
            beside(offset * r)
        for r in range(1, rows + 1):
            past_end(offset * r, fwd, 1.0)
            past_end(offset * r, back if len(back) else fwd[:1], -1.0)
        return out[:n]

    def _try(self, s, d, rel, taken, clear, valid, out, margin):
        if not self.ref.inside(s, margin):
            return False
        M = self.pose(s, d, rel)
        xz = M[3, [0, 2]]
        if any(np.linalg.norm(xz - t) < clear for t in taken):
            return False
        if valid is not None and not valid(s, xz, d, heading(M)):
            return False
        out.append(M)
        taken.append(xz)
        return True


def _on_road(road, xz, yaw):
    """Does a car standing at xz facing yaw touch the track's road surface?"""
    if road is None:
        return False
    f, l = np.array([np.cos(yaw), np.sin(yaw)]), np.array([-np.sin(yaw), np.cos(yaw)])
    pts = xz + np.array([a * f * CAR_L / 2 + b * l * CAR_W / 2 for a in (-1, 0, 1) for b in (-1, 0, 1)])
    ix, iz, inside = road._idx(pts)
    return bool((road.occ[iz, ix] & inside).any())


def parallel_valid(sc: Scene, row: Row, lane_side: bool, on_pit=True, min_lane=5.0):
    """valid(s, xz, d, yaw) for a parallel row of pit boxes. Always: off the track, and not past the
    end of the row where the pit lane narrows. on_pit: the car stands on the pit lane surface. Lane side:
    the pit lane keeps at least min_lane m to drive past the new boxes."""
    road = sc.road
    half = row.depth() / 2
    out = row.side_out()
    wl, wr = getattr(row, "w_left", None), getattr(row, "w_right", None)
    pit, mask = sc.pit, sc.pit_mask

    lane_w = getattr(row, "lane_width", None)

    def valid(s, xz, d, yaw):
        if _on_road(road, xz, yaw):
            return False
        if lane_w is not None and np.interp(s, row.ref.s, wl + wr) < 0.8 * lane_w:
            return False             # past the end of the boxes, where the pit lane narrows to its entry / exit
        if lane_side:
            if wl is not None:
                # far edge of the lane, on the other side of the middle from the boxes
                w_other = np.interp(s, row.ref.s, wr if out > 0 else wl)
                if out * d - half + w_other < min_lane:
                    return False
        if (on_pit or lane_side) and pit is not None and mask is not None:
            ix, iz, inside = pit._idx(np.atleast_2d(xz))
            if not (inside[0] and mask[iz[0], ix[0]]):
                return False
        return True
    return valid


def pit_row(sc: Scene) -> Row:
    """Row of pit boxes, measured along the middle of the pit lane surface."""
    slots = [b for b in sc.slots if b.kind == PIT]
    own = [b for b in slots if not b.added]
    P = np.array([b.xz for b in own]).reshape(-1, 2)
    ref = None
    if sc.pit is not None:
        from .pit import mid_route
        xz, length = mid_route(sc.pit, sc.pit_mask)
        if length > 30 and len(xz) > 3:
            y = sc.pit.height(xz, np.median([b.M[3, 1] for b in own]) if own else 0.0)
            if own:   # point it the way the boxes are numbered
                s, _ = RefLine(xz, y).project(P)
                if len(s) > 1 and np.median(np.diff(s)) < 0:
                    xz, y = xz[::-1], y[::-1]
            ref = RefLine(xz, y)
    if ref is None and len(P):
        ref = _line_through(P, float(np.median([b.M[3, 1] for b in own])))
    if ref is None:
        return None
    row = Row(ref, slots, ground=sc.pit)
    if sc.pit is not None and sc.pit_mask is not None:
        # width of the pit surface across the lane, to keep new boxes off the narrowing entry / exit
        from .centerline import cast_rays
        grid = sc.pit
        occ, grid.occ = grid.occ, sc.pit_mask
        try:
            row.w_left = cast_rays(grid, ref.xz, ref.n, ref.y, 40.0, grid.cell)
            row.w_right = cast_rays(grid, ref.xz, -ref.n, ref.y, 40.0, grid.cell)
        finally:
            grid.occ = occ
        w = row.w_left + row.w_right
        w_box = float(np.median(np.interp(row.s, ref.s, w))) if len(row.s) else float(np.median(w))
        road = sc.road

        def valid(s, xz):
            if np.interp(s, ref.s, w) < 0.8 * w_box:
                return False
            # the car must not stick out onto the track
            return not _on_road(road, xz, heading(row.pose(s, row.d_row, row.rel_row)))
        row.valid = valid
        row.lane_width = w_box
    if not own:   # no boxes yet: cars face the lane, on the side away from the track
        st = sc.own(START)
        if st:
            row.M_ref = st[0].M
            _, _, tyaw = ref.at(np.array([ref.length / 2]), np.zeros(1))
            if np.cos(st[0].yaw - tyaw[0]) < 0:
                row.rel_row = np.pi
    return row


def grid_row(sc: Scene) -> Row | None:
    """Starting grid, measured along fast_lane.ai (or the line through the grid spots).
    Spots repeat every 2 (left, right) when the grid is staggered."""
    slots = [b for b in sc.slots if b.kind == START]
    own = [b for b in slots if not b.added]
    if not own:
        return None
    P = np.array([b.xz for b in own])
    if sc.fast_lane is not None and np.all(sc.fast_lane.project(P)[1] ** 2 < 30 ** 2):
        ref = sc.fast_lane
    else:
        y = float(np.median([b.M[3, 1] for b in own]))
        # the line through a staggered grid is tilted: use the way the spots face, or the
        # line through each side of the grid on its own
        rots = [b.M[:3, :3] for b in own]
        axis = None
        if not all(np.allclose(r, np.eye(3), atol=1e-6) for r in rots):
            a = np.array([b.yaw for b in own])
            m = _circ_median(a)
            axis = np.array([np.cos(m), np.sin(m)])
        elif len(own) >= 4:
            dirs = []
            for side in (P[0::2], P[1::2]):
                if len(side) >= 2:
                    v = np.linalg.svd(side - side.mean(0), full_matrices=False)[2][0]
                    dirs.append(v if not dirs or np.dot(v, dirs[0]) > 0 else -v)
            axis = np.mean(dirs, 0)
            axis /= np.linalg.norm(axis)
        ref = _line_through(P, y, extend=2000.0, axis=axis)
        s, _ = ref.project(P)
        if len(s) > 1 and s[0] < s[1:].mean():     # slot 0 is at the front: point the line forward
            ref = RefLine(ref.xz[::-1], ref.y[::-1])
    period = 2 if len(own) >= 4 else 1
    if len(own) >= 2:
        _, d = ref.project(P)
        if abs(d[0] - d[1]) < 1.0:
            period = 1
    row = Row(ref, slots, spacing=-8.0, period=period, ground=sc.road)
    if sc.road is not None:
        road = sc.road

        def valid(s, xz):
            ix, iz, inside = road._idx(np.atleast_2d(xz))
            return bool(road.occ[iz, ix][0] and inside[0])
        row.valid = valid
    return row


# ------------------------------------------------------------------ writing
def _s(x: str) -> bytes:
    b = x.encode("utf-8")
    return struct.pack("<i", len(b)) + b


def write_dummies_kn5(path: str, named: list[tuple[str, np.ndarray]], root="ac_ailine_pits"):
    """A kn5 holding only empty dummies (no textures, materials or meshes)."""
    out = bytearray(b"sc6969" + struct.pack("<i", 5))
    out += struct.pack("<i", 0) + struct.pack("<i", 0)        # textures, materials
    out += struct.pack("<i", 1) + _s(root) + struct.pack("<i", len(named)) + b"\x01"
    out += np.eye(4, dtype="<f4").tobytes()
    for name, M in named:
        out += struct.pack("<i", 1) + _s(name) + struct.pack("<i", 0) + b"\x01"
        out += np.asarray(M, "<f4").reshape(16).tobytes()
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(out)
    os.replace(tmp, path)


def _names(own_idx, n, kind):
    """n names for new slots: the numbers the track does not use yet, from 0 up."""
    used, out, i = set(own_idx), [], 0
    while len(out) < n:
        if i not in used:
            out.append(f"{kind}{i}")
        i += 1
    return out


def _backup_once(path, log):
    if os.path.isfile(path) and not os.path.exists(path + BACKUP):
        shutil.copy2(path, path + BACKUP)
        log(f"backed up {os.path.basename(path)} -> {os.path.basename(path + BACKUP)}")


def _write_text(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
    os.replace(tmp, path)


def _models_text(track, layout, kn5_name, add: bool):
    """(path, new text or None if unchanged) of models[_layout].ini with our kn5 added or removed,
    keeping the rest of the file as it is."""
    ini = models_ini(track, layout)
    if os.path.isfile(ini):
        text = open(ini, encoding="utf-8", errors="replace").read()
    else:
        if not add:
            return ini, None
        # no models file: AC loads <track>.kn5 (layouts fall back to models.ini)
        src = models_ini(track, None) if layout else None
        if src and os.path.isfile(src):
            text = MARK + open(src, encoding="utf-8", errors="replace").read()
        else:
            main = os.path.basename(os.path.normpath(track)) + ".kn5"
            if not os.path.isfile(os.path.join(track, main)):
                raise FileNotFoundError(f"{track} has no models.ini and no {main}, so it is not clear which "
                                        f"model AC loads. Nothing was changed.")
            text = MARK + f"[MODEL_0]\nFILE={main}\nPOSITION=0,0,0\nROTATION=0,0,0\n"
    parts = re.split(r"(?m)^(?=\s*\[)", text)
    keep = [p for p in parts if not re.search(rf"(?im)^\s*FILE\s*=\s*{re.escape(kn5_name)}\s*$", p)]
    changed = len(keep) != len(parts)
    text = "".join(keep)
    if add:
        nums = [int(n) for n in re.findall(r"(?im)^\s*\[MODEL_(\d+)\]", text)]
        k = max(nums) + 1 if nums else 0
        text = text.rstrip() + f"\n\n[MODEL_{k}]\nFILE={kn5_name}\nPOSITION=0,0,0\nROTATION=0,0,0\n"
        changed = True
    return ini, (text if changed else None)


def _update_ui_pitboxes(track, layout, total, log):
    p = ui_track_json(track, layout)
    if not os.path.isfile(p):
        log(f"(no {os.path.relpath(p, track)}: pit box count for Content Manager not changed)")
        return None
    raw = open(p, encoding="utf-8-sig", errors="replace").read()
    m = re.search(r'("pitboxes"\s*:\s*)("?)(\d+)("?)', raw, re.IGNORECASE)
    if m:
        if int(m.group(3)) == total:
            return None
        new = raw[:m.start()] + f"{m.group(1)}{m.group(2)}{total}{m.group(4)}" + raw[m.end():]
    else:
        try:
            j = json.loads(raw)
        except ValueError:
            log(f"(could not read {p}: pit box count not changed)")
            return None
        j["pitboxes"] = str(total)
        new = json.dumps(j, indent=2, ensure_ascii=False)
    _backup_once(p, log)
    _write_text(p, new)
    log(f"updated {p}: pitboxes = {total}")
    return p


def moved_files(sc: Scene, moved: dict) -> list[str]:
    """kn5 files of the track that moving its own slots changes."""
    own = {(b.kind, b.index): b for b in sc.slots if not b.added}
    return sorted({own[k].src for k in moved if k in own})


def patch_own(sc: Scene, moved: dict, log=print):
    """Move the track's own slots: rewrite their 64-byte matrix in place in the kn5 they are in
    (the file keeps its size and everything else). The original kn5 is kept once as a backup.
    moved: {(kind, index): new 4x4 world matrix}."""
    own = {(b.kind, b.index): b for b in sc.slots if not b.added}
    by_file = {}
    for key, M in moved.items():
        b = own.get(key)
        if b is None or b.offset < 0 or b.parent is None:
            raise ValueError(f"cannot move {key[0]}{key[1]}: its place in the model file is unknown")
        by_file.setdefault(b.src, []).append((b, M))
    done = []
    for fn, items in by_file.items():
        with open(fn, "rb") as f:     # check the file still holds what was read
            for b, _ in items:
                f.seek(b.offset)
                old = np.frombuffer(f.read(64), "<f4").reshape(4, 4).astype(float)
                if not np.allclose(old @ b.parent, b.M, atol=1e-3):
                    raise ValueError(f"{os.path.basename(fn)} changed since it was read; open the editor again")
        _backup_once(fn, log)
        with open(fn, "r+b") as f:
            for b, M in items:
                local = np.asarray(M, float) @ np.linalg.inv(b.parent)
                f.seek(b.offset)
                f.write(local.astype("<f4").tobytes())
        log(f"moved {len(items)} of the track's own boxes / grid spots in {fn}")
        done.append(fn)
    return done


def save_scene(sc: Scene, added_pits: list[np.ndarray], added_starts: list[np.ndarray], log=print, moved=None):
    """Write our kn5 with the added slots, hook it into models.ini and set the pit box count.
    No added slots: our kn5 is removed and models.ini goes back to without it.
    Returns the list of files written."""
    kn5_name = our_kn5(sc.layout)
    kn5 = os.path.join(sc.track, kn5_name)
    own_pit = [b.index for b in sc.own(PIT)]
    own_start = [b.index for b in sc.own(START)]
    named = list(zip(_names(own_pit, len(added_pits), PIT), added_pits)) + \
        list(zip(_names(own_start, len(added_starts), START), added_starts))
    done = []
    ini, text = _models_text(sc.track, sc.layout, kn5_name, bool(named))   # fails before anything is written
    if moved:
        done += patch_own(sc, moved, log)
    if named:
        write_dummies_kn5(kn5, named)
        log(f"wrote {kn5}: {len(added_pits)} pit boxes, {len(added_starts)} grid spots")
        done.append(kn5)
    if text is not None:
        if not named and text.startswith(MARK):     # we made this file: without our boxes it can go
            os.remove(ini)
            log(f"removed {ini}")
        else:
            if not text.startswith(MARK):
                _backup_once(ini, log)
            _write_text(ini, text)
            log(f"updated {ini}")
            done.append(ini)
    if not named and os.path.isfile(kn5):
        os.remove(kn5)
        log(f"removed {kn5}")
    ui = _update_ui_pitboxes(sc.track, sc.layout, len(own_pit) + len(added_pits), log)
    if ui:
        done.append(ui)
    return done
