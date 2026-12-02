"""Load an Assetto Corsa track folder and build a drivable-surface grid."""
from __future__ import annotations

import configparser
import glob
import os
import re
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .kn5 import read_kn5, Kn5Error

DEFAULT_DRIVABLE = {"ROAD", "KERB", "ASPHALT", "TARMAC"}
DEFAULT_PIT = {"PIT", "PITS", "PITLANE"}


# --------------------------------------------------------------------------- ini

def _read_ini(path: str) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(strict=False, interpolation=None,
                                   inline_comment_prefixes=(";", "//"))
    cp.optionxform = str.upper
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        cp.read_string(f.read())
    return cp


def surface_keys(track_dir: str, layout: str | None, include_kerbs: bool = True):
    """Return (valid_keys, all_keys, pit_keys) from surfaces.ini (+ defaults).
    Valid = IS_VALID_TRACK=1 and not a pit lane surface; pit = IS_PITLANE=1."""
    valid, invalid = set(DEFAULT_DRIVABLE), {"GRASS", "SAND", "WALL", "OUT", "GRAVEL"}
    pit, ini_pit = set(DEFAULT_PIT), set()
    cands = []
    if layout:
        cands.append(os.path.join(track_dir, layout, "data", "surfaces.ini"))
    cands.append(os.path.join(track_dir, "data", "surfaces.ini"))
    for p in cands:
        if os.path.isfile(p):
            cp = _read_ini(p)
            for s in cp.sections():
                if not s.upper().startswith("SURFACE"):
                    continue
                key = cp[s].get("KEY", "").strip().upper()
                ok = cp[s].get("IS_VALID_TRACK", "0").strip().startswith("1") and \
                    not cp[s].get("IS_PITLANE", "0").strip().startswith("1")
                if key:
                    (valid if ok else invalid).add(key)
                    (invalid if ok else valid).discard(key)
                    if cp[s].get("IS_PITLANE", "0").strip().startswith("1"):
                        ini_pit.add(key)
            break
    if ini_pit:
        pit = ini_pit
    if not include_kerbs:
        for k in list(valid):
            if "KERB" in k or "CURB" in k:
                valid.discard(k)
                invalid.add(k)
    return valid, valid | invalid | pit, pit


def model_files(track_dir: str, layout: str | None) -> list[str]:
    """kn5 files making up the track (models_<layout>.ini / models.ini / *.kn5)."""
    inis = []
    if layout:
        inis.append(os.path.join(track_dir, f"models_{layout}.ini"))
    inis.append(os.path.join(track_dir, "models.ini"))
    for ini in inis:
        if os.path.isfile(ini):
            cp = _read_ini(ini)
            files = []
            for s in cp.sections():
                fn = cp[s].get("FILE")
                if fn:
                    p = os.path.join(track_dir, fn.strip())
                    if os.path.isfile(p):
                        files.append(p)
            if files:
                return files
    return sorted(glob.glob(os.path.join(track_dir, "*.kn5")))


def make_mesh_filter(valid: set[str], all_keys: set[str], extra_patterns: list[str] | None = None):
    """AC physics meshes are named <digits><KEY>..., e.g. "1ROAD_main", "01ASPH.003".
    A mesh belongs to the LONGEST key that matches, so "01ASPHB" is ASPHB, not ASPH."""
    alt = "|".join(sorted((re.escape(k) for k in all_keys), key=len, reverse=True))
    rx = re.compile(rf"^\d+({alt})", re.IGNORECASE)
    extra = [re.compile(p, re.IGNORECASE) for p in (extra_patterns or [])]

    def f(name: str) -> bool:
        if any(e.search(name) for e in extra):
            return True
        m = rx.match(name)
        return bool(m) and m.group(1).upper() in valid
    return f


@dataclass
class TrackGeometry:
    triangles: np.ndarray            # (T,3,3) world xyz
    dummies: dict[str, np.ndarray]   # name -> 4x4
    mesh_names: list[str]
    pit_triangles: np.ndarray | None = None   # pit lane surface (IS_PITLANE=1)
    wall_triangles: np.ndarray | None = None  # walls / barriers (surface keys containing WALL)
    tri_keys: np.ndarray | None = None        # surface key of each road triangle

    def keys_by_area(self):
        """{key: m2} of the road triangles."""
        t = self.triangles[:, :, [0, 2]]
        a = 0.5 * np.abs((t[:, 1, 0] - t[:, 0, 0]) * (t[:, 2, 1] - t[:, 0, 1])
                         - (t[:, 2, 0] - t[:, 0, 0]) * (t[:, 1, 1] - t[:, 0, 1]))
        return {k: float(a[self.tri_keys == k].sum()) for k in np.unique(self.tri_keys)}


def load_track(track_dir: str, layout: str | None = None, include_kerbs: bool = True,
               mesh_regex: list[str] | None = None, log=print) -> TrackGeometry:
    files = model_files(track_dir, layout)
    if not files:
        raise FileNotFoundError(f"no .kn5 found in {track_dir}")
    valid, all_keys, pit = surface_keys(track_dir, layout, include_kerbs)
    log(f"drivable surface keys: {sorted(valid)}   pit lane keys: {sorted(pit)}")
    road = make_mesh_filter(valid, all_keys, mesh_regex)
    pitf = make_mesh_filter(pit, all_keys)
    wall_keys = {k for k in all_keys if "WALL" in k or "BARRIER" in k or "GUARD" in k} | {"WALL"}
    wallf = make_mesh_filter(wall_keys, all_keys | wall_keys)

    def filt(name):
        return road(name) or pitf(name) or wallf(name)
    tris, dummies, names, pit_tris, wall_tris, tri_keys = [], {}, [], [], [], []
    key_rx = re.compile(r"^\d+(" + "|".join(sorted((re.escape(k) for k in all_keys), key=len, reverse=True))
                        + ")", re.IGNORECASE)
    for fn in files:
        try:
            m = read_kn5(fn, filt)
        except Kn5Error as e:
            log(f"  ! skipped {os.path.basename(fn)}: {e}")
            continue
        dummies.update(m.dummies)
        n_road = n_pit = n_wall = 0
        for mesh in m.meshes:
            t = mesh.vertices[mesh.indices]
            if road(mesh.name):
                tris.append(t)
                names.append(mesh.name)
                km = key_rx.match(mesh.name)
                tri_keys.append(np.full(len(t), km.group(1).upper() if km else "OTHER", dtype=object))
                n_road += 1
            elif pitf(mesh.name):
                pit_tris.append(t)
                n_pit += 1
            else:
                wall_tris.append(t)
                n_wall += 1
        log(f"  {os.path.basename(fn)}: {n_road} road meshes, {n_pit} pit meshes, {n_wall} wall meshes, "
            f"{len(m.dummies)} dummies")
    if not tris:
        raise RuntimeError("no drivable meshes found. Check surfaces.ini keys or pass --mesh-regex")
    return TrackGeometry(np.concatenate(tris), dummies, names,
                         np.concatenate(pit_tris) if pit_tris else None,
                         np.concatenate(wall_tris) if wall_tris else None,
                         np.concatenate(tri_keys).astype(str))


# ------------------------------------------------------------------ raster grid

def _rasterize(triangles, x0, z0, nx, nz, cell):
    """Min / max height of the triangles in each cell of the given raster (cells outside are ignored)."""
    hmin = np.full(nx * nz, np.inf, np.float32)
    hmax = np.full(nx * nz, -np.inf, np.float32)
    A, B, C = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    edge = np.max(np.stack([
        np.hypot(*(A - B)[:, [0, 2]].T),
        np.hypot(*(B - C)[:, [0, 2]].T),
        np.hypot(*(C - A)[:, [0, 2]].T)]), axis=0)
    k_all = np.clip(np.ceil(edge / (cell * 0.7)).astype(int), 1, 600)
    npts = 0
    for k in np.unique(k_all):
        sel = np.nonzero(k_all == k)[0]
        i, j = np.meshgrid(np.arange(k + 1), np.arange(k + 1), indexing="ij")
        m = (i + j) <= k
        w1 = (i[m] / k).astype(np.float32)
        w2 = (j[m] / k).astype(np.float32)
        w0 = 1 - w1 - w2
        per = len(w0)
        chunk = max(1, int(4e6 // per))
        for s in range(0, len(sel), chunk):
            t = sel[s:s + chunk]
            P = (A[t, None, :] * w0[None, :, None] + B[t, None, :] * w1[None, :, None]
                 + C[t, None, :] * w2[None, :, None]).reshape(-1, 3)
            ix = np.floor((P[:, 0] - x0) / cell).astype(np.int64)
            iz = np.floor((P[:, 2] - z0) / cell).astype(np.int64)
            ok = (ix >= 0) & (ix < nx) & (iz >= 0) & (iz < nz)
            lin = iz[ok] * nx + ix[ok]
            y = P[ok, 1].astype(np.float32)
            np.minimum.at(hmin, lin, y)
            np.maximum.at(hmax, lin, y)
            npts += len(P)
    return hmin.reshape(nz, nx), hmax.reshape(nz, nx), npts


class SurfaceGrid:
    """2D grid over the XZ plane. Each cell stores min and max road height so
    two stacked road layers (bridge / tunnel crossings) can be told apart."""

    def __init__(self, triangles: np.ndarray, cell: float = 0.3, margin: float = 5.0,
                 close_iters: int = 2, log=print):
        self.cell = cell
        xz = triangles[:, :, [0, 2]]
        self.x0 = xz[..., 0].min() - margin
        self.z0 = xz[..., 1].min() - margin
        self.nx = int(np.ceil((xz[..., 0].max() + margin - self.x0) / cell)) + 1
        self.nz = int(np.ceil((xz[..., 1].max() + margin - self.z0) / cell)) + 1
        if self.nx * self.nz > 400e6:
            raise MemoryError("track too large for this cell size; increase --cell")
        hmin, hmax, npts = _rasterize(triangles, self.x0, self.z0, self.nx, self.nz, cell)
        occ = np.isfinite(hmin)
        if close_iters > 0:
            closed = ndimage.binary_closing(occ, iterations=close_iters)
            new = closed & ~occ
            if new.any():
                _, (iz, ix) = ndimage.distance_transform_edt(~occ, return_indices=True)
                hmin[new] = hmin[iz[new], ix[new]]
                hmax[new] = hmax[iz[new], ix[new]]
            occ = closed
        self.hmin, self.hmax, self.occ = hmin, hmax, occ
        log(f"surface grid {self.nx}x{self.nz} @ {cell} m, {occ.sum() * cell * cell:,.0f} m² drivable "
            f"({len(triangles):,} triangles, {npts:,} samples)")

    def fill_gaps(self, extra_tris, gap: float = 3.0):
        """Add cells of extra_tris that fill narrow gaps (< gap m) in this surface, e.g. a
        drain or grille strip across the track that is not part of the racing surface keys.
        Wide areas of extra_tris next to the surface (aprons, run-off) are not added."""
        if extra_tris is None or len(extra_tris) == 0:
            return 0
        lo, hi, _ = _rasterize(extra_tris, self.x0, self.z0, self.nx, self.nz, self.cell)
        extra = np.isfinite(lo)
        closed = ndimage.binary_closing(self.occ, iterations=max(1, int(np.ceil(gap / 2 / self.cell))))
        add = closed & extra & ~self.occ
        self.hmin[add] = lo[add]
        self.hmax[add] = hi[add]
        self.occ = self.occ | add
        return int(add.sum())

    def add_near(self, extra_tris, reach: float):
        """Add cells of extra_tris that lie within `reach` m of this surface (e.g. the
        red-white kerb next to the asphalt, but not the painted apron behind it)."""
        if extra_tris is None or len(extra_tris) == 0 or reach <= 0:
            return 0
        lo, hi, _ = _rasterize(extra_tris, self.x0, self.z0, self.nx, self.nz, self.cell)
        lo, hi = lo.reshape(self.occ.shape), hi.reshape(self.occ.shape)
        dist = ndimage.distance_transform_edt(~self.occ) * self.cell
        add = np.isfinite(lo) & ~self.occ & (dist <= reach)
        self.hmin[add] = lo[add]
        self.hmax[add] = hi[add]
        self.occ = self.occ | add
        return int(add.sum())

    def mark_kerbs(self, kerb_tris, reach: float):
        """Remember where the kerbs are. A kerb marks the edge of the track: the track is
        measured only `reach` m onto it, even where the same asphalt continues behind it
        (run-off, an old road alongside)."""
        if kerb_tris is None or len(kerb_tris) == 0:
            return 0
        lo, _, _ = _rasterize(kerb_tris, self.x0, self.z0, self.nx, self.nz, self.cell)
        self.kerb = np.isfinite(lo).reshape(self.occ.shape)
        self.kerb_reach = float(reach)
        return int(self.kerb.sum())

    def cut_bumps(self, step: float = 0.07, near_edge: float = 3.0, pad: float = 0.4):
        """Remove raised objects at the track edge (sausage kerbs, bumps, kerb ends) from
        the drivable area: cells where the surface steps up/down more than `step` m from
        the next cell, within `near_edge` m of the edge, plus `pad` m around them."""
        h = self.hmax
        single = self.occ & np.isfinite(h) & ((self.hmax - self.hmin) < 0.5)
        hh = np.where(single, h, np.nan)
        jump = np.zeros(self.occ.shape, bool)
        for axis in (0, 1):
            d = np.abs(np.diff(hh, axis=axis))
            big = np.nan_to_num(d, nan=0.0) > step
            sl_a = [slice(None)] * 2
            sl_b = [slice(None)] * 2
            sl_a[axis] = slice(0, -1)
            sl_b[axis] = slice(1, None)
            # mark the higher of the two cells (the top of the step)
            hi_a = np.nan_to_num(hh[tuple(sl_a)], nan=-1e9) > np.nan_to_num(hh[tuple(sl_b)], nan=-1e9)
            jump[tuple(sl_a)] |= big & hi_a
            jump[tuple(sl_b)] |= big & ~hi_a
        edge = ndimage.distance_transform_edt(self.occ) * self.cell <= near_edge
        bump = jump & edge
        if not bump.any():
            return 0
        bump = ndimage.binary_dilation(bump, iterations=max(1, int(round(pad / self.cell)))) & self.occ
        self.occ = self.occ & ~bump
        return int(bump.sum())

    def restrict_to_path(self, xz: np.ndarray, radius: float, log=print):
        """Keep only drivable cells within `radius` m of a reference path
        (used to pick a branch where the track splits)."""
        mask = np.zeros_like(self.occ)
        pts = np.vstack([xz, xz[:1]])
        seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
        dense = [pts[:-1]]
        for f in np.linspace(0, 1, int(np.ceil(seg.max() / (self.cell * 0.5))) + 1)[1:-1]:
            dense.append(pts[:-1] + f * np.diff(pts, axis=0))
        d = np.vstack(dense)
        ix, iz, inside = self._idx(d)
        mask[iz[inside], ix[inside]] = True
        dist = ndimage.distance_transform_edt(~mask) * self.cell
        before = self.occ.sum()
        self.occ = self.occ & (dist <= radius)
        log(f"restricted to {radius:.0f} m around reference line: {before * self.cell**2:,.0f} -> "
            f"{self.occ.sum() * self.cell**2:,.0f} m² drivable")

    # -- queries ------------------------------------------------------------
    def _idx(self, xz: np.ndarray):
        ix = np.floor((xz[..., 0] - self.x0) / self.cell).astype(np.int64)
        iz = np.floor((xz[..., 1] - self.z0) / self.cell).astype(np.int64)
        inside = (ix >= 0) & (ix < self.nx) & (iz >= 0) & (iz < self.nz)
        return np.clip(ix, 0, self.nx - 1), np.clip(iz, 0, self.nz - 1), inside

    def occupied(self, xz: np.ndarray, h: np.ndarray | float, tol: float = 2.5) -> np.ndarray:
        ix, iz, inside = self._idx(xz)
        lo, hi = self.hmin[iz, ix], self.hmax[iz, ix]
        ok = self.occ[iz, ix] & inside
        return ok & ((np.abs(lo - h) < tol) | (np.abs(hi - h) < tol))

    def height(self, xz: np.ndarray, h_hint: np.ndarray | float) -> np.ndarray:
        """Road height at xz, choosing the layer nearest to h_hint."""
        ix, iz, inside = self._idx(xz)
        lo, hi = self.hmin[iz, ix].astype(float), self.hmax[iz, ix].astype(float)
        h_hint = np.broadcast_to(np.asarray(h_hint, float), lo.shape)
        out = np.where(np.abs(lo - h_hint) <= np.abs(hi - h_hint), lo, hi)
        bad = ~(self.occ[iz, ix] & inside) | ~np.isfinite(out)
        return np.where(bad, h_hint, out)
