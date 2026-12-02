"""Read / write Assetto Corsa AI spline files (fast_lane.ai, pit_lane.ai).

Layout (little endian), checked against files AC itself writes:
  header : int32 version (7), int32 pointCount, int32 lapTime (0), int32 sampleCount (0)
  points : pointCount x { float x, y, z, float length (cumulative m), int32 id }
  extra  : int32 extraCount (= pointCount), then per point 18 floats:
           [0] speed m/s   [1] gas 0..1   [2] brake 0..1   [3] obsolete lat G (0)
           [4] radius m    [5] side left  [6] side right   [7] camber
           [8] direction (-1 / +1, sign of turn)           [9..11] road normal x,y,z
           [12] length to next point  [13..15] forward unit vector x,y,z
           [16] tag (0)    [17] grade (= forward.y)
  grid   : int32 hasGrid (1), float3 maxExtreme, float3 minExtreme (y = 0),
           int32 neighbours (10), float cellSize (10 m),
           int32 nx, then nx x { int32 nz, nz x { int32 count, count x int32 point index } }
           Each cell lists the `neighbours` points nearest to its centre (xz), nearest first.
           The bounds are the line's xz bounding box padded by 350 m.

AC does NOT rebuild the extra data or the grid from a points-only file, so a
header+points file is ignored / breaks the AI. We always write the full form.
"""
from __future__ import annotations

import os
import struct

import numpy as np

_PT = [("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("len", "<f4"), ("id", "<i4")]
GRID_PAD = 350.0
GRID_CELL = 10.0
GRID_NEIGHBOURS = 10


def compute_extras(xyz, closed, speed, gas, brake, side_left, side_right, normals=None, camber=None):
    """Per-point 18-float payload. side_left/right are in AC's convention
    (AC's left is the -X side when looking along +Z, i.e. mirrored from a
    standard right-handed xz plot)."""
    xyz = np.asarray(xyz, np.float64)
    n = len(xyz)
    nxt = np.roll(xyz, -1, 0) - xyz
    if not closed:
        nxt[-1] = xyz[-1] - xyz[-2]
    seg = np.linalg.norm(nxt, axis=1).clip(1e-6)
    fwd = nxt / seg[:, None]
    # turn direction / radius from the change of heading in the xz plane
    t = fwd[:, [0, 2]] / np.linalg.norm(fwd[:, [0, 2]], axis=1, keepdims=True).clip(1e-9)
    tp = np.roll(t, 1, 0)
    if not closed:
        tp[0] = t[0]
    cross = tp[:, 0] * t[:, 1] - tp[:, 1] * t[:, 0]
    kap = cross / np.roll(seg, 1).clip(1e-6)
    kap = np.convolve(np.r_[kap[-2:], kap, kap[:2]], np.ones(5) / 5, "valid") if closed else \
        np.convolve(np.pad(kap, 2, mode="edge"), np.ones(5) / 5, "valid")
    radius = 1.0 / np.maximum(np.abs(kap), 1e-6)
    direction = np.where(kap > 0, -1.0, 1.0)
    if normals is None:
        normals = np.tile([0.0, 1.0, 0.0], (n, 1))
    ex = np.zeros((n, 18), np.float64)
    ex[:, 0] = speed
    ex[:, 1] = gas
    ex[:, 2] = brake
    ex[:, 4] = radius
    ex[:, 5] = side_left
    ex[:, 6] = side_right
    ex[:, 7] = 0.0 if camber is None else camber
    ex[:, 8] = direction
    ex[:, 9:12] = normals
    ex[:, 12] = seg
    ex[:, 13:16] = fwd
    ex[:, 17] = fwd[:, 1]
    return ex


def _grid_bytes(xyz) -> bytes:
    from scipy.spatial import cKDTree
    xz = np.asarray(xyz, np.float64)[:, [0, 2]]
    mn = xz.min(0) - GRID_PAD
    mx = xz.max(0) + GRID_PAD
    nx, nz = (np.floor((mx - mn) / GRID_CELL).astype(int)).tolist()
    k = min(GRID_NEIGHBOURS, len(xz))
    ix, iz = np.meshgrid(np.arange(nx), np.arange(nz), indexing="ij")
    centres = np.c_[mn[0] + (ix.ravel() + 0.5) * GRID_CELL, mn[1] + (iz.ravel() + 0.5) * GRID_CELL]
    _, nn = cKDTree(xz).query(centres, k)
    nn = np.asarray(nn, np.int32).reshape(nx, nz, k)
    # per x column: [nz] then nz x ([k] + k indices)
    cells = np.concatenate([np.full((nx, nz, 1), k, np.int32), nn], axis=2).reshape(nx, nz * (k + 1))
    cols = np.concatenate([np.full((nx, 1), nz, np.int32), cells], axis=1)
    head = struct.pack("<i3f3fif", 1, mx[0], 0.0, mx[1], mn[0], 0.0, mn[1], GRID_NEIGHBOURS, GRID_CELL)
    return head + struct.pack("<i", nx) + cols.astype("<i4").tobytes()


def atomic_write(path: str, data: bytes):
    """Write to a temp file and swap it in, so the target is never left empty or half-written."""
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    if os.path.getsize(path) != len(data):
        raise OSError(f"{path}: wrote {os.path.getsize(path)} bytes, expected {len(data)}")


def pit_extras(speed, gas, brake):
    """Payload as AC writes it for pit_lane.ai: speed, gas, brake, direction = 1, rest 0."""
    ex = np.zeros((len(speed), 18))
    ex[:, 0], ex[:, 1], ex[:, 2], ex[:, 8] = speed, gas, brake, 1.0
    return ex


def write_side_csv(path: str, edge_xyz: np.ndarray, closed: bool = True):
    """data/side_l.csv / side_r.csv: one row per fast_lane point,
    "x,y,-z,t" (AC stores z negated here), t = distance along the edge / edge length."""
    e = np.asarray(edge_xyz, float)
    seg = np.linalg.norm(np.diff(e[:, [0, 2]], axis=0), axis=1)
    tot = seg.sum() + (np.linalg.norm(e[0, [0, 2]] - e[-1, [0, 2]]) if closed else 0.0)
    t = np.r_[seg, 0.0].cumsum() / max(tot, 1e-9) if closed else np.r_[0, seg.cumsum()] / max(tot, 1e-9)
    t = np.clip(t, 0, 1)
    rows = "".join(f"{x:.4f},{y:.4f},{-z:.4f},{tt:.6f}\r\n" for (x, y, z), tt in zip(e, t))
    atomic_write(path, rows.encode("ascii"))


def write_ai(path: str, xyz: np.ndarray, closed: bool = True, extras: np.ndarray | None = None,
             grid: bool = True, version: int = 7):
    xyz = np.asarray(xyz, np.float64)
    seg = np.linalg.norm(np.diff(xyz, axis=0), axis=1)
    length = np.r_[0, np.cumsum(seg)]
    n = len(xyz)
    if extras is None:
        z = np.zeros(n)
        extras = compute_extras(xyz, closed, z + 30.0, z, z, z + 5.0, z + 5.0)
    rec = np.zeros(n, dtype=_PT)
    rec["x"], rec["y"], rec["z"] = xyz[:, 0], xyz[:, 1], xyz[:, 2]
    rec["len"] = length
    rec["id"] = np.arange(n)
    data = b"".join([struct.pack("<4i", version, n, 0, 0), rec.tobytes(), struct.pack("<i", n),
                     np.asarray(extras, "<f4").tobytes(),
                     _grid_bytes(xyz) if grid else struct.pack("<i", 0)])
    atomic_write(path, data)


def read_ai(path: str) -> dict:
    with open(path, "rb") as f:
        data = f.read()
    version, n, lap, samples = struct.unpack_from("<4i", data, 0)
    off = 16
    rec = np.frombuffer(data, dtype=_PT, count=n, offset=off)
    off += 20 * n
    out = {"version": version, "count": n, "lap_time": lap, "sample_count": samples,
           "xyz": np.c_[rec["x"], rec["y"], rec["z"]].astype(float), "length": rec["len"].astype(float),
           "extras": None, "grid": None, "tail_bytes": len(data) - off}
    if len(data) >= off + 4:
        ec = struct.unpack_from("<i", data, off)[0]
        if ec == n and len(data) >= off + 4 + 72 * n:
            out["extras"] = np.frombuffer(data, "<f4", 18 * n, off + 4).reshape(n, 18).astype(float)
            off += 4 + 72 * n
            out["tail_bytes"] = len(data) - off
            if len(data) >= off + 40 and struct.unpack_from("<i", data, off)[0] == 1:
                _, *b, nb, cell, nx = struct.unpack_from("<i6fifi", data, off)
                p = off + 40
                nz = struct.unpack_from("<i", data, p)[0] if nx else 0
                out["grid"] = {"max": b[:3], "min": b[3:], "neighbours": nb, "cell": cell, "nx": nx, "nz": nz}
                try:
                    for _ in range(nx):
                        cz = struct.unpack_from("<i", data, p)[0]
                        p += 4
                        for _ in range(cz):
                            p += 4 + 4 * struct.unpack_from("<i", data, p)[0]
                    out["tail_bytes"] = len(data) - p
                except struct.error:
                    out["grid"]["broken"] = True
    return out


def describe(path: str) -> str:
    d = read_ai(path)
    xyz = d["xyz"]
    lines = [f"{path}", f"  version {d['version']}, {d['count']} points, lapTime field {d['lap_time']}, "
             f"sampleCount {d['sample_count']}",
             f"  length {d['length'][-1]:.1f} m, mean spacing {np.mean(np.diff(d['length'])):.2f} m",
             f"  bbox x[{xyz[:,0].min():.0f},{xyz[:,0].max():.0f}] y[{xyz[:,1].min():.0f},{xyz[:,1].max():.0f}]"
             f" z[{xyz[:,2].min():.0f},{xyz[:,2].max():.0f}]"]
    if d["extras"] is not None:
        lines.append("  extra data columns (min / mean / max):")
        for i in range(18):
            c = d["extras"][:, i]
            lines.append(f"    [{i:2d}] {c.min():10.3f} {c.mean():10.3f} {c.max():10.3f}")
    else:
        lines.append("  NO extra data - AC cannot use this file (points only)")
    g = d["grid"]
    if g:
        lines.append(f"  grid {g['nx']} x {g['nz']} cells of {g['cell']:.0f} m, {g['neighbours']} neighbours"
                     + ("  (BROKEN)" if g.get("broken") else ""))
    elif d["extras"] is not None:
        lines.append("  no lookup grid")
    lines.append(f"  trailing bytes: {d['tail_bytes']}")
    return "\n".join(lines)
