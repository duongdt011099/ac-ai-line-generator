"""Command line: generate an Assetto Corsa fast_lane.ai from the track model.

    python -m ac_ailine.generate "C:/.../content/tracks/mytrack" [--layout gp] [--install]
    python -m ac_ailine.generate --inspect path/to/fast_lane.ai
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import time

import numpy as np
from scipy.spatial import cKDTree

from .aifile import write_ai, read_ai, describe, compute_extras, pit_extras, write_side_csv
from .pit import build_pit_lane
from .trackmap import bridge_off_road, far_from_surface, map_overlay, map_route
from .hints import make_hints, wall_distances, write_hints
from .centerline import walk, refine, left_normals, Centerline
from .junctions import (find_junctions, build_alternative, plot_junctions, apply_choices, draw_junction_map,
                        locate, suggest_from_map)
from .racing_line import optimise, spline_line, speed_profile, vertical_curvature, RacingLine, _curvature
from .track import load_track, SurfaceGrid


def _vec(s):
    return np.array([float(v) for v in s.split(",")])


def find_start(dummies, grid, args, log):
    if args.start:
        p = _vec(args.start)
        xz, y = p[[0, 2]] if len(p) == 3 else p, (p[1] if len(p) == 3 else 0.0)
        d = _vec(args.dir) if args.dir else None
        if d is None:
            raise SystemExit("--start needs --dir dx,dz")
        return xz, d / np.linalg.norm(d), y
    if args.seed_ai:
        ai = read_ai(args.seed_ai)["xyz"]
        d = ai[min(10, len(ai) - 1), [0, 2]] - ai[0, [0, 2]]
        log(f"start/direction from seed line {args.seed_ai}")
        return ai[0, [0, 2]], d / np.linalg.norm(d), ai[0, 1]
    names = {k.upper(): k for k in dummies}
    for key in ("AC_START_0", "AC_PIT_0", "AC_HOTLAP_START_0"):
        if key in names:
            m = dummies[names[key]]
            pos = m[3, :3]
            d, how = _start_direction(dummies, names, key)
            log(f"start: {how}  pos=({pos[0]:.1f}, {pos[1]:.1f}, {pos[2]:.1f}), "
                f"direction ({d[0]:+.2f}, {d[1]:+.2f})")
            return pos[[0, 2]], d, pos[1]
    raise SystemExit("no AC_START_0 / AC_PIT_0 dummy found; use --start x,y,z --dir dx,dz or --seed-ai")


def _start_direction(dummies, names, key):
    """Driving direction at a start dummy (AC_START_0 etc.).

    Grid slots are usually staggered left/right, so "slot 0 minus slot 1" can be
    tens of degrees off the straight. Use the dummy's own facing direction (local Z),
    checked against the line through all the grid slots; slot order (slot 0 is at
    the front) only decides which way is forward."""
    prefix = key[:-1]
    slots = sorted((k for k in names if k.startswith(prefix) and k[len(prefix):].isdigit()),
                   key=lambda k: int(k[len(prefix):]))
    P = np.array([dummies[names[k]][3, [0, 2]] for k in slots])
    ref = P[0] - P[1:].mean(0) if len(P) > 1 else None      # points forward
    axis = None
    if len(P) >= 3:
        c = P - P.mean(0)
        axis = np.linalg.svd(c, full_matrices=False)[2][0]
        if ref is not None and np.dot(axis, ref) < 0:
            axis = -axis
    rot = dummies[names[key]][:3, :3]
    z = dummies[names[key]][2, [0, 2]].astype(float)
    zl = np.linalg.norm(z)
    if zl > 1e-6 and not np.allclose(rot, np.eye(3), atol=1e-6):   # identity = no orientation given
        z = z / zl
        if ref is not None and np.dot(z, ref) < 0:
            z = -z
        refn = ref / np.linalg.norm(ref) if ref is not None and np.linalg.norm(ref) > 1e-6 else None
        agrees = abs(np.dot(z, axis)) > 0.9 if axis is not None else \
            (refn is None or np.dot(z, refn) > 0.7)   # 2 slots: staggered, so allow up to 45 deg
        if agrees:
            return z, f"{key} facing direction" + (f" (agrees with {len(P)} grid slots)" if axis is not None else "")
    if axis is not None:
        return axis, f"line through {len(P)} grid slots"
    if ref is not None:
        return ref / np.linalg.norm(ref), f"{slots[0]} -> ahead of {slots[1]}"
    raise SystemExit(f"could not work out the driving direction at {key}; use --start x,y,z --dir dx,dz")


def is_circuit(dummies):
    names = {k.upper() for k in dummies}
    return "AC_TIME_0_L" in names and "AC_AB_FINISH_L" not in names


def start_finish_point(dummies):
    names = {k.upper(): k for k in dummies}
    if "AC_TIME_0_L" in names and "AC_TIME_0_R" in names:
        a = dummies[names["AC_TIME_0_L"]][3, [0, 2]]
        b = dummies[names["AC_TIME_0_R"]][3, [0, 2]]
        return (a + b) / 2
    return None


def resolve_junctions(grid, cl, args, log, ask=None):
    """Find road splits, draw both options, and let the user pick A or B.

    ask(junctions, picture_path, draw, ext) -> "AB..." lets a GUI answer instead of the console;
    draw(fig, px) draws the whole track with the splits marked and returns its Axes, ext is the
    track's [xmin, xmax, zmin, zmax] (for viewer.MapViewer)."""
    js = find_junctions(grid, cl, log=log)
    if not js:
        return cl
    for j in js:
        j.alt = build_alternative(grid, cl, j, args.max_width, log=log)
    js = [j for j in js if j.alt is not None]
    if not js:
        return cl
    for j in js:
        locate(cl, j)
    # two grass islands can belong to the same split (same bypass): ask about it once
    keep = []
    for j in js:
        if j.where is not None and any(np.linalg.norm(j.where - k.where) < 25.0 for k in keep):
            continue
        keep.append(j)
    js = keep
    for i, j in enumerate(js):
        j.id = i + 1
    # the track's own map.png (when it lines up with the road) shows which branch is the
    # track: splits it decides are settled without asking (the other branch is a service
    # road, run-off or another layout); only the ones it cannot tell are shown
    overlay = map_overlay(args.track, args.layout, grid, log=log)
    if overlay is not None:
        for j in js:
            suggest_from_map(cl, j, overlay)
            if j.map_cov is not None:
                log(f"  junction {j.id}: on {overlay.name}: A {j.map_cov[0]:.0%}, B {j.map_cov[1]:.0%}"
                    f" -> {'take ' + j.suggest if j.suggest else 'the map does not tell'}")
    decided = {j.id: j.suggest for j in js if j.suggest}
    open_js = [j for j in js if j.id not in decided]
    if args.choices:
        open_js = js                     # the user's answers win over the map
    elif decided:
        log(f"\n{len(decided)} of {len(js)} road split(s) decided by the track's map"
            + (f"; {len(open_js)} left to choose" if open_js else ""))

    answers = {}
    pic = None
    if open_js:
        os.makedirs(args.out, exist_ok=True)
        pic = os.path.abspath(os.path.join(args.out, "junctions.png"))
        try:
            plot_junctions(grid, cl, open_js, pic, overlay)
            log(f"\n{len(open_js)} junction(s) to choose - see {pic}")
        except Exception as e:
            log(f"\n{len(open_js)} junction(s) to choose, but the picture could not be saved ({e}).\n"
                f"  Tip: use --out with a folder outside Downloads, e.g. --out C:\ai_out")
            pic = None
    default = "".join(j.suggest or "A" for j in open_js)

    if not open_js:
        pass
    elif args.choices:
        answers = dict(zip([j.id for j in js], args.choices.upper().ljust(len(js), "A")))
    elif ask is not None:
        occ, ext = preview_surface(grid, max_px=100000)

        def draw(fig, px):           # for the fast zoomable viewer: draw(fig, px) -> Axes
            def surface(ax):
                ax._zoom_image = ZoomImage(ax, occ, ext, px=px, cmap=ROAD_CMAP, alpha=0.22, interpolation="nearest")
            return draw_junction_map(fig, cl, open_js, overlay, surface)
        ans = (ask(open_js, pic, draw, ext) or default).upper()
        answers = {j.id: (c if c in "AB" else d) for j, c, d in zip(open_js, ans.ljust(len(open_js), "?"), default)}
    elif sys.stdin is not None and sys.stdin.isatty():
        try:
            if os.name == "nt" and pic:
                os.startfile(pic)  # open the picture for the user
        except Exception:
            pass
        for j in open_js:
            d = j.suggest or "A"
            w = j.where if j.where is not None else j.center
            while True:
                ans = input(f"  Junction {j.id} at (x={w[0]:.0f}, z={w[1]:.0f}): "
                            f"take A (orange, solid) or B (blue, dashed)? [{d}]: ").strip().upper() or d
                if ans in ("A", "B"):
                    break
            answers[j.id] = ans
    else:
        answers = {j.id: j.suggest or "A" for j in open_js}
        log("  (not interactive: using A; pass --choices to pick, e.g. --choices AB)")
    choices = "".join(answers.get(j.id) or decided.get(j.id) or "A" for j in js)
    log(f"junction choices: {choices}   (re-run with --choices {choices} to skip the questions)")
    return apply_choices(grid, cl, js, choices, args.max_width, log=log)


def list_layouts(track):
    out = set()
    for name in os.listdir(track):
        full = os.path.join(track, name)
        if os.path.isdir(full) and (os.path.isdir(os.path.join(full, "data")) or os.path.isdir(os.path.join(full, "ai"))):
            out.add(name)
        if name.lower().startswith("models_") and name.lower().endswith(".ini"):
            out.add(name[7:-4])
    return sorted(out)


def check_track_and_layout(args):
    """Fail early with a clear message on a wrong folder or layout name."""
    import difflib
    if not os.path.isdir(args.track):
        raise SystemExit(f"ERROR: track folder not found: {args.track}")
    layouts = list_layouts(args.track)
    has_default = os.path.isfile(os.path.join(args.track, "models.ini")) or \
        os.path.isdir(os.path.join(args.track, "data"))
    if args.layout:
        if args.layout not in layouts:
            hint = difflib.get_close_matches(args.layout, layouts, n=1)
            msg = f"ERROR: layout '{args.layout}' not found in {args.track}."
            if hint:
                msg += f"\n       Did you mean:  --layout {hint[0]}"
            msg += f"\n       Available layouts: {', '.join(layouts) or '(none - leave out --layout)'}"
            raise SystemExit(msg)
    elif layouts and not has_default:
        raise SystemExit(f"ERROR: this track has several layouts, choose one with --layout:\n"
                         f"       {', '.join(layouts)}")


KERB_LIKE = re.compile(r"KERB|CURB|RUMBLE|KRB|SAUSAGE", re.IGNORECASE)


def racing_surface(geo, pts, from_route, log=print):
    """Surface keys the race is run on: those under the route (or the starting grid),
    plus kerbs. Other keys may be marked valid for track limits (aprons, run-off,
    gravel, service roads, old banking) but are not where the racing line goes."""
    keys = geo.tri_keys
    uniq = np.unique(keys)
    if len(uniq) <= 1 or pts is None or len(pts) == 0:
        return None
    t = geo.triangles[:, :, [0, 2]]
    rng = np.random.default_rng(0)
    r = rng.random((len(t), 4, 2))
    r = np.where(r.sum(2, keepdims=True) > 1, 1 - r, r)
    samp = (t[:, 0, None] + r[..., :1] * (t[:, 1, None] - t[:, 0, None])
            + r[..., 1:] * (t[:, 2, None] - t[:, 0, None])).reshape(-1, 2)
    skeys = np.repeat(keys, 4)
    d, j = cKDTree(samp).query(pts)
    under = skeys[j[d < 2.0]]
    if len(under) == 0:
        return None
    share = {k: np.mean(under == k) for k in uniq}
    main = {k for k in uniq if share[k] >= (0.05 if from_route else 0.2)}
    main |= {k for k in uniq if KERB_LIKE.search(k)}
    if not main or main == set(uniq):
        return None
    area = geo.keys_by_area()
    left = sorted((k for k in uniq if k not in main), key=lambda k: -area.get(k, 0))
    log(f"racing surface: {', '.join(sorted(main))} (from the {'route' if from_route else 'starting grid'}); "
        f"left out as aprons / run-off: {', '.join(left)}")
    return main


def racing_grid(geo, main, cell, kerb_width=0.5, log=print):
    """Drivable grid for the racing line: the main surfaces, kerbs only up to `kerb_width`
    m beyond them (the red-white kerb, not the painted apron or sausage kerbs behind it),
    narrow gaps filled, and raised objects at the edge cut out."""
    keys = np.unique(geo.tri_keys)
    main = set(keys) if main is None else set(main)
    kerb = {k for k in main if KERB_LIKE.search(k)}
    core = main - kerb
    if not core or kerb_width is None:
        core, kerb = main, set()
    sel_core = np.isin(geo.tri_keys, list(core))
    sel_kerb = np.isin(geo.tri_keys, list(kerb))
    grid = SurfaceGrid(geo.triangles[sel_core], cell=cell, log=log)
    if kerb:
        n = grid.add_near(geo.triangles[sel_kerb], kerb_width)
        grid.mark_kerbs(geo.triangles[sel_kerb], kerb_width)
        log(f"  kerbs ({', '.join(sorted(kerb))}): the track ends {kerb_width:g} m onto the first kerb "
            f"(also where asphalt run-off continues behind it); {n * cell * cell:,.0f} m2 of kerb used")
    n = grid.fill_gaps(geo.triangles[~sel_core], gap=3.0)
    if n:
        log(f"  filled {n * cell * cell:,.0f} m2 of narrow gaps (drains, grilles) from the other surfaces")
    n = grid.cut_bumps()
    if n:
        log(f"  cut out {n * cell * cell:,.0f} m2 around raised objects at the track edge (sausage kerbs, steps)")
    return grid


def build(args, log=print, ask=None):
    t0 = time.time()
    check_track_and_layout(args)
    geo = load_track(args.track, args.layout, not args.no_kerbs, args.mesh_regex, log=log)
    grid = SurfaceGrid(geo.triangles, cell=args.cell, log=log)
    used_map = False
    if args.follow:
        # use an existing line (even a rough one) as the path instead of walking:
        # it decides which branch to take wherever the road splits
        ref = read_ai(args.follow)["xyz"]
        if args.reverse:
            ref = ref[::-1]
        closed = np.linalg.norm(ref[0, [0, 2]] - ref[-1, [0, 2]]) < 30
        cl = Centerline(ref[:, [0, 2]], ref[:, 1], np.zeros(len(ref)), np.zeros(len(ref)), closed)
        log(f"path from {args.follow} ({len(ref)} pts, {'closed' if closed else 'open'})")
    else:
        sxz, sdir, sy = find_start(geo.dummies, grid, args, log)
        if args.reverse:
            sdir = -sdir
        # the track's map.png is always used when it lines up with the road
        route = map_route(args.track, args.layout, grid, sxz, sdir, log=log)
        if route is not None and not route[1] and is_circuit(geo.dummies):
            log("map: the traced route does not close into a lap - falling back to tracing the road")
            route = None
        # route points nowhere near any drivable surface (a stale map.png), checked on the full surface
        far = far_from_surface(grid, route[0]) if route is not None else None
        if not args.all_surfaces:
            starts = np.array([m[3, [0, 2]] for k, m in geo.dummies.items() if k.upper().startswith("AC_START_")])
            main = racing_surface(geo, route[0] if route is not None else (starts if len(starts) else sxz[None]),
                                  route is not None, log=log)
            del grid
            grid = racing_grid(geo, main, args.cell, kerb_width=args.kerb_width, log=log)
        if route is not None:
            # the track's own map decides the route: no road-split questions needed;
            # where the picture is off the road (older than the model), the road is followed
            xz, _ = bridge_off_road(route[0], route[1], grid, far, log=log)
            y = np.empty(len(xz))
            h = sy
            for i in range(len(xz)):          # follow the road's height layer from the start
                h = float(grid.height(xz[i:i + 1], h)[0])
                y[i] = h
            cl = Centerline(xz, y, np.zeros(len(xz)), np.zeros(len(xz)), route[1])
            used_map = True
        else:
            cl = walk(grid, sxz, sdir, sy, step=1.0, max_width=args.max_width, log=log)
        if route is None and not cl.closed and is_circuit(geo.dummies):
            seg = np.linalg.norm(np.diff(cl.xz, axis=0), axis=1).sum()
            end = cl.xz[-1]
            raise SystemExit(
                f"ERROR: this is a circuit, but tracing the track got lost after {seg:,.0f} m at "
                f"(x={end[0]:.0f}, z={end[1]:.0f}) and never came back to the start.\n"
                f"  Nothing was written: an unfinished line makes AI cars drive off its end into the wall.\n"
                f"  Try: --follow <an existing fast_lane.ai for this track, even a rough one>,\n"
                f"       or --start x,y,z --dir dx,dz on the main straight,\n"
                f"       or check that the road's surface keys are listed as drivable above.")
    cl = refine(grid, cl, spacing=2.0, max_width=args.max_width, anchor=cl.xz if used_map else None)
    if not args.follow and not used_map and not args.no_junctions:
        cl = resolve_junctions(grid, cl, args, log, ask)
    log(f"centreline: {len(cl.xz)} pts, width median {np.median(cl.w_left + cl.w_right):.1f} m "
        f"(min {np.min(cl.w_left + cl.w_right):.1f}, max {np.max(cl.w_left + cl.w_right):.1f})")

    # keep the car clear of walls standing at the track edge (margin alone is measured to the
    # middle of the car: fine next to a kerb, too close next to a barrier)
    wall_l, wall_r = wall_distances(cl, geo.wall_triangles) if args.wall_clearance > 0 else (None, None)
    line, cy, alpha, cxz, wl, wr = optimise(cl, margin=args.margin, spacing=args.opt_spacing,
                                           iterations=args.iterations, refine_passes=args.refine_passes,
                                           mu=args.mu, a_acc=args.accel, a_brake=args.brake,
                                           v_max=args.vmax / 3.6, wall_left=wall_l, wall_right=wall_r,
                                           wall_clear=args.wall_clearance, log=log)
    p, s, k = spline_line(line, cl.closed, spacing=args.spacing)

    # rotate so point 0 sits on the start/finish line
    sf = start_finish_point(geo.dummies)
    if cl.closed and sf is not None:
        i0 = int(np.argmin(np.linalg.norm(p - sf, axis=1)))
        p, k = np.roll(p, -i0, 0), np.roll(k, -i0)
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]

    # heights + side distances via nearest centreline node
    tree = cKDTree(cxz)
    _, j = tree.query(p)
    y = grid.height(p, cy[j])
    cn = left_normals(cxz, cl.closed)
    off = np.einsum("ij,ij->i", p - cxz[j], cn[j])
    side_l, side_r = wl[j] - off, wr[j] + off

    # crests and compressions change the grip (the car goes light over the top of Raidillon)
    kv = vertical_curvature(s, y, cl.closed)
    v, gas, brake, lap = speed_profile(s, k, cl.closed, mu=args.mu, a_acc=args.accel,
                                       a_brake=args.brake, v_max=args.vmax / 3.6, kv=kv)
    rl = RacingLine(p, y, s, k, side_l, side_r, v, gas, brake, lap, cl.closed)
    log(f"racing line: {s[-1]:,.0f} m, {len(p)} pts, est. lap {int(lap // 60)}:{lap % 60:06.3f} "
        f"(vmax {v.max() * 3.6:.0f} km/h, vmin {v.min() * 3.6:.0f} km/h)  [{time.time() - t0:.1f}s]")
    return geo, grid, cl, cxz, wl, wr, rl


def save_outputs(args, grid, cl, cxz, wl, wr, rl, log=print, geo=None):
    os.makedirs(args.out, exist_ok=True)
    xyz = np.c_[rl.xz[:, 0], rl.y, rl.xz[:, 1]]
    ai_path = os.path.join(args.out, "fast_lane.ai")
    # road normal from the surface: heights 1.5 m either side and along the line
    lat = left_normals(rl.xz, rl.closed)
    hl = grid.height(rl.xz + 1.5 * lat, rl.y)
    hr = grid.height(rl.xz - 1.5 * lat, rl.y)
    fwd = (np.roll(xyz, -1, 0) - xyz) if rl.closed else np.gradient(xyz, axis=0)
    lat3 = np.c_[3.0 * lat[:, 0], hl - hr, 3.0 * lat[:, 1]]
    nrm = np.cross(fwd, lat3)
    nrm *= np.sign(nrm[:, 1:2]).clip(-1, 1) + (nrm[:, 1:2] == 0)
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True).clip(1e-9)
    # AC's "left" is our right (its x axis is mirrored relative to our xz plane)
    extras = compute_extras(xyz, rl.closed, rl.speed, rl.gas, rl.brake,
                            rl.side_right, rl.side_left, normals=nrm)
    write_ai(ai_path, xyz, rl.closed, extras)
    csv = os.path.join(args.out, "racing_line.csv")
    np.savetxt(csv, np.c_[xyz, rl.s, rl.speed * 3.6, rl.gas, rl.brake, rl.side_left, rl.side_right, rl.curvature],
               delimiter=",", fmt="%.4f",
               header="x,y,z,distance_m,speed_kmh,gas,brake,side_left_m,side_right_m,curvature",
               comments="")
    log(f"wrote {ai_path}\nwrote {csv}")

    # track edges (data/side_l.csv, side_r.csv): one row per fast_lane point
    edge_l = rl.xz - lat * rl.side_right[:, None]   # AC's left = our right
    edge_r = rl.xz + lat * rl.side_left[:, None]
    for name, e in (("side_l.csv", edge_l), ("side_r.csv", edge_r)):
        p = os.path.join(args.out, name)
        write_side_csv(p, np.c_[e[:, 0], rl.y, e[:, 1]], rl.closed)
        log(f"wrote {p}")

    # AI hints (data/ai_hints.ini)
    hints_path = os.path.join(args.out, "ai_hints.ini")
    if os.path.exists(hints_path):
        os.remove(hints_path)
    if not args.no_hints:
        try:
            secs = make_hints(rl, geo.wall_triangles if geo is not None else None, mu=args.mu, log=log)
            write_hints(hints_path, secs)
            log(f"wrote {hints_path}")
        except Exception as e:  # pragma: no cover
            log(f"ai hints: failed ({e}) - ai_hints.ini not generated")

    # pit lane
    pit_xz = None
    pit_path = os.path.join(args.out, "pit_lane.ai")
    if os.path.exists(pit_path):
        os.remove(pit_path)
    if geo is not None and not args.no_pit:
        try:
            pit = build_pit_lane(geo.pit_triangles, geo.dummies, rl.xz, rl.y, rl.closed,
                                 road_tris=geo.triangles, lead=args.pit_lead, wall_tris=geo.wall_triangles,
                                 log=log)
        except Exception as e:  # pragma: no cover
            log(f"pit lane: failed ({e}) - pit_lane.ai not generated")
            pit = None
        if pit is not None:
            pit_xz, pit_y = pit
            ps = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pit_xz, axis=0), axis=1))]
            pv, pgas, pbrk, _ = speed_profile(ps, _curvature(pit_xz, False), False, mu=args.mu,
                                              a_acc=args.accel, a_brake=args.brake,
                                              v_max=args.pit_speed / 3.6)
            write_ai(pit_path, np.c_[pit_xz[:, 0], pit_y, pit_xz[:, 1]], False,
                     pit_extras(pv, pgas, pbrk), grid=False)
            log(f"wrote {pit_path}")

    if not args.no_preview:
        try:
            png = os.path.join(args.out, "preview.png")
            plot(grid, cxz, wl, wr, cl.closed, rl, png, pit_xz)
            log(f"wrote {png}")
        except Exception as e:  # pragma: no cover
            log(f"(preview skipped: {e})")
    if args.install:
        install_ai(args.track, args.layout, args.out, log, backup=not args.no_backup)
    return pit_xz


INSTALL_FILES = (("fast_lane.ai", "ai"), ("pit_lane.ai", "ai"), ("side_l.csv", "data"), ("side_r.csv", "data"),
                 ("ai_hints.ini", "data"))


def install_targets(track, layout, out_dir):
    """[(src, dst)] for the generated files that exist in out_dir."""
    base = os.path.join(track, layout) if layout else track
    return [(os.path.join(out_dir, name), os.path.join(base, sub, name))
            for name, sub in INSTALL_FILES if os.path.isfile(os.path.join(out_dir, name))]


def install_ai(track, layout, out_dir, log=print, backup=True, only=None, backups=None):
    """Copy the generated files into the track (ai/ and data/).
    backup=True keeps a .bak-<date> copy of each file it replaces; False just overwrites.
    only: file names to install (default: all); backups: a dict that gets dst -> backup path."""
    stamp = time.strftime(".bak-%Y%m%d-%H%M%S")
    done = []
    for src, dst in install_targets(track, layout, out_dir):
        if only is not None and os.path.basename(dst) not in only:
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        size = os.path.getsize(src)
        if size == 0:
            raise OSError(f"{src} is empty - generate again before installing")
        if backup and os.path.exists(dst) and os.path.getsize(dst) > 0:
            shutil.copy2(dst, dst + stamp)
            log(f"backed up {dst} -> {os.path.basename(dst + stamp)}")
            if backups is not None:
                backups[dst] = dst + stamp
        tmp = dst + ".tmp"
        shutil.copy2(src, tmp)
        try:
            os.replace(tmp, dst)  # swap in whole: dst is never left empty
        except PermissionError:
            os.remove(tmp)
            raise OSError(f"{dst} is in use. Close Assetto Corsa (and Content Manager's track preview), "
                          f"then install again.")
        if os.path.getsize(dst) != size:
            raise OSError(f"{dst}: copied {os.path.getsize(dst)} bytes, expected {size}")
        log(f"installed -> {dst} ({size:,} bytes)")
        done.append(dst)
    return done


def preview_surface(grid, max_px=3000):
    """(occupancy image, extent) of the drivable grid, downsampled to at most max_px."""
    step = max(1, int(max(grid.nx, grid.nz) / max_px))
    occ = grid.occ[::step, ::step]
    ext = [grid.x0, grid.x0 + grid.nx * grid.cell, grid.z0, grid.z0 + grid.nz * grid.cell]
    return occ, ext


def preview_figsize(ext):
    span = max(ext[1] - ext[0], ext[3] - ext[2])
    return (14, 14 * (ext[3] - ext[2]) / span + 1)


def _road_cmap():
    from matplotlib.colors import ListedColormap
    return ListedColormap([(0, 0, 0, 0), (1, 1, 1, 1)])   # off-road transparent, road white


ROAD_CMAP = _road_cmap()


class ZoomImage:
    """The drivable surface as an image that is re-cut for the visible area on every zoom/pan,
    at about `px` pixels across: fast to redraw, and sharp when zoomed in."""

    def __init__(self, ax, occ, ext, px=1400, **kw):
        self.ax, self.occ, self.ext, self.px = ax, occ, ext, px
        self.cx = (ext[1] - ext[0]) / occ.shape[1]
        self.cz = (ext[3] - ext[2]) / occ.shape[0]
        self.key = None
        self._busy = False
        data, extent, self.key = self._cut(ext[0], ext[1], ext[2], ext[3])
        self.im = ax.imshow(data, origin="lower", extent=extent, vmin=0, vmax=1, **kw)
        ax.callbacks.connect("xlim_changed", self._update)
        ax.callbacks.connect("ylim_changed", self._update)

    def _cut(self, x0, x1, z0, z1):
        nz, nx = self.occ.shape
        i0 = int(np.clip(np.floor((x0 - self.ext[0]) / self.cx), 0, nx - 1))
        i1 = int(np.clip(np.ceil((x1 - self.ext[0]) / self.cx), i0 + 1, nx))
        j0 = int(np.clip(np.floor((z0 - self.ext[2]) / self.cz), 0, nz - 1))
        j1 = int(np.clip(np.ceil((z1 - self.ext[2]) / self.cz), j0 + 1, nz))
        step = max(1, int(np.ceil(max(i1 - i0, j1 - j0) / self.px)))
        data = self.occ[j0:j1:step, i0:i1:step]
        extent = [self.ext[0] + i0 * self.cx, self.ext[0] + (i0 + data.shape[1] * step) * self.cx,
                  self.ext[2] + j0 * self.cz, self.ext[2] + (j0 + data.shape[0] * step) * self.cz]
        return data, extent, (i0, i1, j0, j1, step)

    def _update(self, _ax=None):
        if self._busy:
            return
        x0, x1 = sorted(self.ax.get_xlim())
        y0, y1 = sorted(self.ax.get_ylim())
        data, extent, key = self._cut(x0, x1, y0, y1)
        if key == self.key:
            return
        self._busy = True
        try:
            auto = self.ax.get_autoscalex_on(), self.ax.get_autoscaley_on()
            self.ax.set_autoscale_on(False)          # re-cutting the image must not move the view
            self.im.set_data(data)
            self.im.set_extent(extent)
            self.ax.set_autoscalex_on(auto[0])
            self.ax.set_autoscaley_on(auto[1])
            self.key = key
        finally:
            self._busy = False


# the racing line is drawn in one solid colour that stands out on the dark map and the light preview.png
# (the app's accent red; magenta dashes = pit lane, green = start)
LINE_COLOR = "#ff4b2b"


def preview_caption(rl, pit_xz=None):
    lap = rl.lap_time
    v = rl.speed * 3.6
    txt = (f"Generated AI line: {rl.s[-1]:,.0f} m, est. lap {int(lap // 60)}:{lap % 60:06.3f}.   "
           f"Red line = racing line ({v.min():.0f} to {v.max():.0f} km/h).   "
           f"Grey lines = track edges.   Green dot + arrow = start and direction.")
    if pit_xz is not None:
        txt += "   Magenta dashed = pit lane."
    return txt


def draw_preview(fig, occ, ext, cxz, wl, wr, closed, rl, pit_xz=None, zoom_px=None):
    """Draw the track edges, the racing line (one solid colour), the pit lane and the start on fig.
    zoom_px: interactive figure - the plot fills the whole figure with no axis text (the caption
    goes in the window instead; see preview_caption) and the surface image is re-cut for the view
    at ~zoom_px pixels. Both keep zooming and panning fast."""
    ax = fig.add_subplot(111)
    style = dict(cmap="Greys", alpha=0.35, interpolation="nearest")
    edge = "#444"
    if zoom_px:            # the zoomable view is dark (theme.MAP_BG): road light grey on dark
        style = dict(cmap=ROAD_CMAP, alpha=0.22, interpolation="nearest")
        edge = "#8d97aa"
        ax._zoom_image = ZoomImage(ax, occ, ext, px=zoom_px, **style)
    else:
        ax.imshow(occ, origin="lower", extent=ext, **style)
    n = left_normals(cxz, closed)
    for w, sgn in ((wl, 1), (wr, -1)):
        e = cxz + n * (sgn * w)[:, None]
        if closed:
            e = np.vstack([e, e[:1]])
        ax.plot(e[:, 0], e[:, 1], color=edge, lw=0.6)
    pts = np.vstack([rl.xz, rl.xz[:1]]) if closed else rl.xz
    ax.plot(pts[:, 0], pts[:, 1], color=LINE_COLOR, lw=2.0, solid_capstyle="round", label="racing line")
    if pit_xz is not None:
        ax.plot(*pit_xz.T, "--", color="magenta", lw=1.4, label="pit lane")
    ax.plot(*rl.xz[0], "o", color="lime", ms=8, label="point 0 / start")
    ax.annotate("", xy=rl.xz[min(15, len(rl.xz) - 1)], xytext=rl.xz[0],
                arrowprops=dict(arrowstyle="->", color="lime", lw=2))
    if zoom_px:
        ax.set_position([0, 0, 1, 1])
        ax.set_aspect("equal", adjustable="datalim")   # fill the whole window, show more track instead of bars
        ax.set_xticks([])
        ax.set_yticks([])
        ax.invert_yaxis()
        return ax
    ax.set_aspect("equal")
    ax.invert_yaxis()  # AC is y-up, so seen from above +Z points down the screen
    ax.set_xlabel("X (m)")
    ax.set_ylabel("Z (m)")
    lap = rl.lap_time
    ax.set_title(f"Generated AI line — {rl.s[-1]:,.0f} m, est. lap {int(lap // 60)}:{lap % 60:06.3f}")
    ax.legend(loc="upper right")
    return ax


def plot(grid, cxz, wl, wr, closed, rl, path, pit_xz=None):
    from matplotlib.figure import Figure   # no pyplot: safe to call from a worker thread
    occ, ext = preview_surface(grid)
    fig = Figure(figsize=preview_figsize(ext), dpi=110)
    draw_preview(fig, occ, ext, cxz, wl, wr, closed, rl, pit_xz)
    fig.tight_layout()
    from .imgsave import save_png
    save_png(fig, path)


def make_parser():
    from . import __copyright__, __url__
    ap = argparse.ArgumentParser(description="Generate Assetto Corsa fast_lane.ai from the track model",
                                 epilog=f"{__copyright__} - {__url__}")
    ap.add_argument("track", nargs="?", help="track folder (content/tracks/<name>)")
    ap.add_argument("--layout", help="layout sub-folder (e.g. gp, national)")
    ap.add_argument("--out", default="ai_out", help="output folder (default ai_out)")
    ap.add_argument("--no-backup", action="store_true",
                    help="with --install: overwrite the track's files without keeping .bak copies")
    ap.add_argument("--install", action="store_true",
                    help="copy fast_lane.ai, pit_lane.ai (ai/) and side_l/side_r.csv, ai_hints.ini (data/) into the track; backs up old files unless --no-backup")
    ap.add_argument("--inspect", metavar="AI_FILE", help="print info about an existing .ai file and exit")
    g = ap.add_argument_group("track extraction")
    g.add_argument("--cell", type=float, default=0.3, help="grid resolution in m (default 0.3)")
    g.add_argument("--no-kerbs", action="store_true", help="do not treat kerbs as drivable")
    g.add_argument("--kerb-width", type=float, default=0.5,
                   help="how far (m) onto a kerb the track counts (default 0.5: with --margin 1.2 the "
                        "AI's wheels just touch the kerb). The first kerb is the track edge, even "
                        "where asphalt continues behind it")
    g.add_argument("--mesh-regex", action="append", help="extra regex for drivable mesh names (repeatable)")
    g.add_argument("--max-width", type=float, default=40.0, help="max half-width searched (m)")
    g.add_argument("--start", help="override start position x,y,z")
    g.add_argument("--dir", help="override start direction dx,dz")
    g.add_argument("--seed-ai", help="take start/direction from an existing .ai file")
    g.add_argument("--follow", metavar="AI_FILE",
                   help="use an existing (even rough) line as the path; picks the branch wherever the road splits")
    g.add_argument("--choices", help="answers for the junction questions, e.g. AB (A = auto branch, B = other)")
    g.add_argument("--no-junctions", action="store_true", help="don't look for road splits")
    g.add_argument("--all-surfaces", action="store_true",
                   help="race on every surface marked valid in surfaces.ini (default: only the ones the route uses + kerbs)")
    g.add_argument("--reverse", action="store_true", help="drive the other way")
    g = ap.add_argument_group("pit lane")
    g.add_argument("--no-pit", action="store_true", help="don't generate pit_lane.ai")
    g.add_argument("--no-hints", action="store_true", help="don't generate data/ai_hints.ini")
    g.add_argument("--pit-speed", type=float, default=70.0, help="pit lane speed, km/h (default 70)")
    g.add_argument("--pit-lead", type=float, default=200.0,
                   help="metres of track before the pit entry / after the exit included in pit_lane.ai")
    g = ap.add_argument_group("racing line")
    g.add_argument("--margin", type=float, default=1.2, help="distance kept from track edge, m (default 1.2 ≈ half a car)")
    g.add_argument("--wall-clearance", type=float, default=2.5,
                   help="where a wall is at the track edge, keep the middle of the car this far from it, m "
                        "(default 2.5: ~1.5 m beside the car; 0 = off)")
    g.add_argument("--refine-passes", type=int, default=5,
                   help="grip-weighted passes that pull the line out to the full width before/after "
                        "corners (0 = plain minimum-curvature line)")
    g.add_argument("--iterations", type=int, default=4, help="optimiser re-linearisation passes")
    g.add_argument("--opt-spacing", type=float, default=3.0, help="optimiser node spacing, m")
    g.add_argument("--spacing", type=float, default=1.0, help="output point spacing, m")
    g = ap.add_argument_group("speed estimate (target speeds in fast_lane.ai; also shape the line)")
    g.add_argument("--mu", type=float, default=1.3)
    g.add_argument("--accel", type=float, default=6.0, help="m/s²")
    g.add_argument("--brake", type=float, default=11.0, help="m/s²")
    g.add_argument("--vmax", type=float, default=290.0, help="km/h")
    ap.add_argument("--no-preview", action="store_true")
    return ap


def main(argv=None):
    ap = make_parser()
    args = ap.parse_args(argv)

    if args.inspect:
        print(describe(args.inspect))
        return 0
    if not args.track:
        ap.error("track folder required")
    geo, grid, cl, cxz, wl, wr, rl = build(args)
    save_outputs(args, grid, cl, cxz, wl, wr, rl, geo=geo)
    return 0


if __name__ == "__main__":
    sys.exit(main())
