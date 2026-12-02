"""Build synthetic AC tracks (kn5 + surfaces.ini) to test the generator.

  gp_test  : closed GP-style loop with hairpin, chicane, varying width,
             elevation, kerbs, grass, and a pit lane branching off the main straight
  fig8     : figure-eight with a bridge (road crosses over itself, 8 m higher)
"""
import os
import struct
import sys

import numpy as np
from scipy.interpolate import CubicSpline


# ----------------------------------------------------------------- kn5 writer
def s(x: str) -> bytes:
    b = x.encode()
    return struct.pack("<i", len(b)) + b


def dummy(name, M, children):
    out = struct.pack("<i", 1) + s(name) + struct.pack("<i", len(children)) + b"\x01"
    out += np.asarray(M, "<f4").reshape(16).tobytes()
    return out + b"".join(children)


def mesh(name, verts, tris, mat=0):
    vc = len(verts)
    vb = np.zeros((vc, 11), "<f4")
    vb[:, :3] = verts
    vb[:, 4] = 1.0
    out = struct.pack("<i", 2) + s(name) + struct.pack("<i", 0) + b"\x01" + b"\x01\x01\x00"
    out += struct.pack("<i", vc) + vb.tobytes()
    idx = np.asarray(tris, "<u2").reshape(-1)
    out += struct.pack("<i", len(idx)) + idx.tobytes()
    out += struct.pack("<iiff", mat, 0, 0.0, 1e9) + np.zeros(3, "<f4").tobytes() + struct.pack("<f", 100.0) + b"\x01"
    return out


def translate(t):
    M = np.eye(4)
    M[3, :3] = t
    return M


def write_kn5(path, root_children):
    out = b"sc6969" + struct.pack("<ii", 6, 0)
    out += struct.pack("<i", 1) + struct.pack("<i", 1) + s("tex.dds") + struct.pack("<I", 8) + b"DDS 1234"
    out += struct.pack("<i", 2)
    for name in ("asphalt", "grass"):
        out += s(name) + s("ksPerPixel") + b"\x00\x00" + struct.pack("<i", 0)
        out += struct.pack("<i", 1) + s("ksDiffuse") + struct.pack("<f", 0.5) + bytes(36)
        out += struct.pack("<i", 1) + s("txDiffuse") + struct.pack("<i", 0) + s("tex.dds")
    out += dummy("root", np.eye(4), root_children)
    with open(path, "wb") as f:
        f.write(out)


# -------------------------------------------------------------- geometry help
def strip(center_xz, y, w_left, w_right, closed, seg_split=1):
    t = np.roll(center_xz, -1, 0) - np.roll(center_xz, 1, 0) if closed else np.gradient(center_xz, axis=0)
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    n = np.c_[-t[:, 1], t[:, 0]]
    L = center_xz + n * w_left[:, None]
    R = center_xz - n * w_right[:, None]
    verts = np.empty((2 * len(center_xz), 3))
    verts[0::2] = np.c_[L[:, 0], y, L[:, 1]]
    verts[1::2] = np.c_[R[:, 0], y, R[:, 1]]
    m = len(center_xz)
    tris = []
    for i in range(m if closed else m - 1):
        a, b = 2 * i, 2 * i + 1
        c, d = 2 * ((i + 1) % m), 2 * ((i + 1) % m) + 1
        tris += [(a, b, c), (b, d, c)]
    return verts, np.array(tris), n


def chunked_meshes(prefix, verts, tris, offset, max_v=60000):
    """Split into <65k vertex meshes (uint16 indices)."""
    out = []
    per = max_v // 2 * 2
    ntri_per = per - 2
    k = 0
    for s0 in range(0, len(tris), ntri_per):
        tt = tris[s0:s0 + ntri_per]
        used, inv = np.unique(tt, return_inverse=True)
        out.append(mesh(f"{prefix}{k:02d}", verts[used] - offset, inv.reshape(-1, 3)))
        k += 1
    return out


def spline_loop(ctrl, spacing):
    ctrl = np.vstack([ctrl, ctrl[:1]])
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(ctrl, axis=0), axis=1))]
    cs = CubicSpline(s, ctrl, bc_type="periodic")
    # re-param by arc length
    ss = np.linspace(0, s[-1], 20000, endpoint=False)
    p = cs(ss)
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    total = arc[-1] + np.linalg.norm(p[0] - p[-1])
    n = int(total / spacing)
    st = np.linspace(0, total, n, endpoint=False)
    return np.c_[np.interp(st, arc, p[:, 0]), np.interp(st, arc, p[:, 1])], total


def gp_test(out_dir):
    os.makedirs(os.path.join(out_dir, "data"), exist_ok=True)
    ctrl = np.array([
        [0, 0], [300, 0], [520, 0], [600, 40], [610, 130], [560, 190],   # long straight, T1 right
        [470, 200], [430, 240], [445, 300], [520, 330], [600, 380],      # esses
        [610, 450], [570, 480], [520, 460], [500, 420],                  # hairpin
        [440, 400], [380, 430], [330, 400], [280, 430], [230, 400],      # chicane-ish wiggle
        [120, 420], [20, 380], [-60, 300], [-80, 180], [-60, 60]], float)
    c, total = spline_loop(ctrl, 2.0)
    m = len(c)
    u = np.arange(m) / m
    wl = 6.0 + 1.5 * np.sin(2 * np.pi * u * 3)
    wr = 6.0 + 1.0 * np.cos(2 * np.pi * u * 5)
    y = 12 * np.sin(2 * np.pi * u) + 4 * np.sin(2 * np.pi * u * 4)
    rv, rt, n = strip(c, y, wl, wr, True)
    # kerbs on outer edge (1 m wide) on the whole loop, outside the road
    kv_l, kt_l, _ = strip(c + n * (wl + 0.5)[:, None], y, np.full(m, 0.5), np.full(m, 0.5), True)
    kv_r, kt_r, _ = strip(c - n * (wr + 0.5)[:, None], y, np.full(m, 0.5), np.full(m, 0.5), True)
    # grass beyond kerbs (must be ignored)
    gv, gt, _ = strip(c + n * (wl + 11)[:, None], y - 0.05, np.full(m, 10), np.full(m, 10), True)
    # pit lane: branches off the right side of the main straight (z = 0, x 60..420)
    # main straight runs +x; right of +x travel is -z in our left-normal convention? compute from n
    # pit lane: runs along the right side of the main straight, joined by tapers
    i_a = int(np.argmin(np.linalg.norm(c - [40, 0], axis=1)))
    i_b = int(np.argmin(np.linalg.norm(c - [460, 0], axis=1)))
    ids = np.arange(i_a, i_b + 1)
    sd = (ids - i_a) * 2.0
    L = sd[-1]
    off = np.interp(sd, [0, 70, L - 70, L], [wr[ids[0]] - 2, 18, 18, wr[ids[-1]] - 2])
    pc = c[ids] - n[ids] * off[:, None]
    py = y[ids]
    pv, pt, _ = strip(pc, py, np.full(len(ids), 3.5), np.full(len(ids), 3.5), False)
    side = -n[i_a]

    offset = np.array([100.0, 0.0, -50.0])  # meshes live under a translated dummy
    children = (chunked_meshes("1ROAD_main", rv, rt, offset) + chunked_meshes("1KERB_l", kv_l, kt_l, offset)
                + chunked_meshes("1KERB_r", kv_r, kt_r, offset) + chunked_meshes("1GRASS", gv, gt, offset)
                + chunked_meshes("1PIT_lane", pv, pt, offset))
    track = dummy("TRACK_GROUP", translate(offset), children)
    # start grid on the straight, travel +x. AC_START_1 behind slot 0
    def pos(x, lat=0.0):
        i = int(np.argmin(np.linalg.norm(c - [x, 0], axis=1)))
        p = c[i] + n[i] * lat
        return np.array([p[0], y[i] + 0.3, p[1]])
    def facing(p, t):
        """Dummy at p whose local Z (the way the car faces) is t."""
        t = np.asarray(t, float) / np.linalg.norm(t)
        M = np.eye(4)
        M[2, [0, 2]] = t
        M[0, [0, 2]] = t[1], -t[0]
        M[3, :3] = p
        return M
    # grid: staggered pairs, 8 m between rows, facing +x
    dums = [dummy(f"AC_START_{k}", facing(pos(140 - 4 * k, 2 if k % 2 == 0 else -2), (1, 0)), []) for k in range(6)]
    # pit boxes: a row of 6, 10 m apart, on the far side of the pit lane, angled 30 deg into the lane
    for k in range(6):
        j = 80 + 5 * k
        p = pc[j] + side * 2.0
        a = np.deg2rad(-30)
        dums.append(dummy(f"AC_PIT_{k}", facing(np.r_[p[0], py[j] + 0.3, p[1]],
                                                 (np.cos(a), np.sin(a) * np.sign(side[1]))), []))
    dums += [dummy("AC_TIME_0_L", translate(pos(150, 8)), []), dummy("AC_TIME_0_R", translate(pos(150, -8)), [])]
    write_kn5(os.path.join(out_dir, "gp_test.kn5"), [track] + dums)
    with open(os.path.join(out_dir, "data", "surfaces.ini"), "w") as f:
        f.write("[SURFACE_0]\nKEY=ROAD\nIS_VALID_TRACK=1\n\n[SURFACE_1]\nKEY=KERB\nIS_VALID_TRACK=1\n\n"
                "[SURFACE_2]\nKEY=GRASS\nIS_VALID_TRACK=0\n\n"
                "[SURFACE_3]\nKEY=PIT\nIS_VALID_TRACK=1\nIS_PITLANE=1\n")
    print(f"gp_test: {total:.0f} m, {len(rt) + len(pt)} road triangles")


def fig8(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    a = 350.0
    t = np.linspace(0, 2 * np.pi, 6000, endpoint=False)
    x = a * np.cos(t) / (1 + np.sin(t) ** 2)
    z = a * np.sin(t) * np.cos(t) / (1 + np.sin(t) ** 2)
    p = np.c_[x, z]
    arc = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    total = arc[-1] + np.linalg.norm(p[0] - p[-1])
    st = np.linspace(0, total, int(total / 2), endpoint=False)
    c = np.c_[np.interp(st, arc, x), np.interp(st, arc, z)]
    tt = np.interp(st, arc, t)
    d = np.angle(np.exp(1j * (tt - np.pi / 2)))
    y = 8.0 * np.exp(-(d / 0.5) ** 2)  # bridge over the crossing at t = pi/2
    m = len(c)
    rv, rt, n = strip(c, y, np.full(m, 6.0), np.full(m, 6.0), True)
    children = chunked_meshes("1ROAD", rv, rt, np.zeros(3))
    i0 = int(np.argmin(np.linalg.norm(c - [a, 0], axis=1)))  # rightmost point, heading
    p0 = np.r_[c[i0][0], y[i0], c[i0][1]]
    p1 = np.r_[c[i0 - 4][0], y[i0 - 4], c[i0 - 4][1]]
    dums = [dummy("AC_START_0", translate(p0), []), dummy("AC_START_1", translate(p1), [])]
    write_kn5(os.path.join(out_dir, "fig8.kn5"), [dummy("G", np.eye(4), children)] + dums)
    print(f"fig8: {total:.0f} m")


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else "synthetic"
    gp_test(os.path.join(base, "gp_test"))
    fig8(os.path.join(base, "fig8"))
