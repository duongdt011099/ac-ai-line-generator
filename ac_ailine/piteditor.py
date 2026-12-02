"""Pit box editor window: add, move and turn pit boxes and grid spots on a zoomable map.

Every box can be selected, dragged and turned: the track's own ones (grey / outlined green),
added pit boxes (red) and added grid spots (green). Added ones are saved to an extra kn5; moving
the track's own ones rewrites just their position in the track's kn5 (see pitboxes.py).

Copyright (c) 2026 duongdt011099 - https://github.com/duongdt011099
"""
from __future__ import annotations

import os
import threading
import traceback
import tkinter as tk
from tkinter import messagebox, ttk

import numpy as np

from . import theme as T
from .pitboxes import (BACKUP, CAR_L, CAR_W, PIT, START, _names, default_frame, grid_row, heading, load_scene,
                       models_ini, moved_files, our_kn5, parallel_valid, pit_row, save_scene, ui_track_json,
                       with_pose)

PIT_FILL = "#3a7bd5"      # pit lane surface on the map
MAP_ALPHA = 0.8           # the track's map.png picture over the surfaces
STEP = np.deg2rad(5)      # one turn of Q / E / the buttons / Ctrl+wheel
FINE = np.deg2rad(1)      # Shift+wheel
SIDE_AUTO, SIDE_LANE, SIDE_BEHIND = "Auto", "Lane side", "Behind the boxes"


class PitEditor(tk.Toplevel):
    def __init__(self, parent, track, layout, name, log):
        super().__init__(parent)
        self.withdraw()                       # shown once the dark title bar is set
        from .gui import TIPS, tip
        self.TIPS, self.tip = TIPS, tip
        self.title(f"Pit boxes - {name}" + (f" ({layout})" if layout else ""))
        self.transient(parent)
        self.track, self.layout, self.name, self.log = track, layout, name, log
        self.sc = self.prow = self.grow = None
        self.pits: list[np.ndarray] = []      # added pit boxes (4x4)
        self.starts: list[np.ndarray] = []    # added grid spots
        self.moved: dict = {}                 # (kind, index) -> 4x4 for the track's own slots that were moved
        self.undo: list = []
        self.sels: list = []                  # selected slots, (kind, "own" | "added", i); last = clicked last
        self.dirty = False
        self._drag = None                     # (ref, grab offset) while dragging a box
        self._press = None                    # (x, y) of a press on empty map
        self.viewer = None
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{int(sw * 0.85)}x{int(sh * 0.85)}+{int(sw * 0.07)}+{int(sh * 0.04)}")
        self.minsize(900, 600)

        self.v_count = tk.IntVar(value=8)
        self.v_click = tk.BooleanVar(value=True)
        self.v_snap = tk.BooleanVar(value=True)
        self.v_grid = tk.BooleanVar(value=True)
        self.v_map = tk.BooleanVar(value=True)
        self.v_side = tk.StringVar(value=SIDE_AUTO)
        self.v_off = tk.DoubleVar(value=6.0)
        self.v_info = tk.StringVar(value="Reading the track…")
        self.v_grid_info = tk.StringVar(value="")
        self.v_sel = tk.StringVar(value="Click a box to select it.")

        self.side = ttk.Frame(self, padding=10, width=370)
        self.side.pack(side="right", fill="y")
        self.side.pack_propagate(False)
        self.mapf = ttk.Frame(self)
        self.mapf.pack(side="left", fill="both", expand=True)
        self.loading = ttk.Label(self.mapf, text="Reading the track's model…", foreground=T.SUBTLE)
        self.loading.pack(pady=40)
        self._build_side()
        self._set_enabled(False)

        self.protocol("WM_DELETE_WINDOW", self._close)
        for k in ("<Delete>", "<BackSpace>"):
            self.bind(k, lambda _e: self._delete_selected())
        for k in ("<Control-z>", "<Control-Z>"):
            self.bind(k, lambda _e: self._undo())
        for k, d in (("q", -STEP), ("Q", -STEP), ("e", STEP), ("E", STEP), ("f", np.pi), ("F", np.pi)):
            self.bind(f"<KeyPress-{k}>", lambda e, d=d: self._key_turn(e, d))
        self.bind("<Escape>", lambda _e: self._select(None))
        for k in ("<Control-a>", "<Control-A>"):
            self.bind(k, self._select_all)
        T.dark_titlebar(self)
        self.deiconify()
        self.after(50, lambda: T.dark_titlebar(self))

        self._result = None
        threading.Thread(target=self._load, daemon=True).start()
        self.after(100, self._wait_load)

    @property
    def sel(self):
        """The box clicked last (None when nothing is selected)."""
        return self.sels[-1] if self.sels else None

    @sel.setter
    def sel(self, ref):
        self.sels = [] if ref is None else [ref]

    def _selection(self):
        return [r for r in self.sels if self._valid(r)]

    # ---------- side panel
    def _build_side(self):
        s, tip, TIPS = self.side, self.tip, self.TIPS
        ttk.Label(s, text="Pit boxes", font=T.FONT_TITLE).pack(anchor="w")
        ttk.Label(s, textvariable=self.v_info, wraplength=340, justify="left").pack(anchor="w", pady=(4, 4))
        self.c_map = ttk.Checkbutton(s, text="Show the track map (map.png)", variable=self.v_map,
                                     command=lambda: self.viewer and self.viewer.refresh())
        self.c_map.pack(anchor="w", pady=(0, 8))
        tip(TIPS["pe_map"], self.c_map)

        f = ttk.LabelFrame(s, text="Add boxes", padding=6)
        f.pack(fill="x")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=2)
        self.b_add = ttk.Button(row, text="Add to the row", command=self._auto_add, style="Accent.TButton")
        self.b_add.pack(side="left")
        sp = ttk.Spinbox(row, textvariable=self.v_count, from_=1, to=60, increment=1, width=5)
        sp.pack(side="left", padx=6)
        ttk.Label(row, text="boxes").pack(side="left")
        tip(TIPS["pe_add"], self.b_add, sp)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 2))
        self.b_par = ttk.Button(row, text="Add a parallel row", command=self._add_parallel, style="Accent.TButton")
        self.b_par.pack(side="left")
        ttk.Label(row, text="beside box 0", foreground=T.SUBTLE).pack(side="left", padx=6)
        tip(TIPS["pe_parallel"], self.b_par)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="Side").pack(side="left")
        self.cb_side = ttk.Combobox(row, textvariable=self.v_side, state="readonly", width=15,
                                    values=(SIDE_AUTO, SIDE_LANE, SIDE_BEHIND))
        self.cb_side.pack(side="left", padx=(4, 10))
        tip(TIPS["pe_side"], self.cb_side)
        ttk.Label(row, text="Rows apart").pack(side="left")
        self.sp_off = ttk.Spinbox(row, textvariable=self.v_off, from_=2.0, to=30.0, increment=0.5, width=5)
        self.sp_off.pack(side="left", padx=4)
        ttk.Label(row, text="m").pack(side="left")
        tip(TIPS["pe_offset"], self.sp_off)
        c = ttk.Checkbutton(f, text="Click on the map to add a box", variable=self.v_click)
        c.pack(anchor="w", pady=2)
        tip(TIPS["pe_click"], c)
        c = ttk.Checkbutton(f, text="Line pit boxes up with the row", variable=self.v_snap)
        c.pack(anchor="w", pady=2)
        tip(TIPS["pe_snap"], c)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 2))
        self.b_undo = ttk.Button(row, text="Undo", command=self._undo)
        self.b_undo.pack(side="left")
        self.b_clear = ttk.Button(row, text="Remove all added", command=self._clear)
        self.b_clear.pack(side="left", padx=6)
        tip(TIPS["pe_undo"], self.b_undo)
        tip(TIPS["pe_clear"], self.b_clear)

        f = ttk.LabelFrame(s, text="Selected box", padding=6)
        f.pack(fill="x", pady=(8, 0))
        ttk.Label(f, textvariable=self.v_sel, wraplength=330, justify="left").pack(anchor="w", pady=(0, 4))
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.b_left = ttk.Button(row, text="⟲ 5°", width=6, command=lambda: self._turn(-STEP))
        self.b_left.pack(side="left")
        self.b_right = ttk.Button(row, text="⟳ 5°", width=6, command=lambda: self._turn(STEP))
        self.b_right.pack(side="left", padx=4)
        self.b_flip = ttk.Button(row, text="Turn round", command=lambda: self._turn(np.pi))
        self.b_flip.pack(side="left")
        tip(TIPS["pe_turn"], self.b_left, self.b_right, self.b_flip)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(4, 0))
        self.b_del = ttk.Button(row, text="Delete", command=self._delete_selected)
        self.b_del.pack(side="left")
        self.b_reset = ttk.Button(row, text="Put back where it was", command=self._reset_selected)
        self.b_reset.pack(side="left", padx=4)
        tip(TIPS["pe_delete"], self.b_del)
        tip(TIPS["pe_reset"], self.b_reset)

        f = ttk.LabelFrame(s, text="Starting grid", padding=6)
        f.pack(fill="x", pady=8)
        self.c_grid = ttk.Checkbutton(f, text="Also add grid spots (one per pit box)", variable=self.v_grid,
                                      command=self._changed)
        self.c_grid.pack(anchor="w")
        tip(TIPS["pe_grid"], self.c_grid)
        ttk.Label(f, textvariable=self.v_grid_info, wraplength=330, foreground=T.MUTED,
                  justify="left").pack(anchor="w", pady=(4, 0))

        ttk.Label(s, text="Grey = the track's pit boxes, red = added ones. Outlined green = the track's grid "
                          "spots, filled green = added ones. The short line on each box is the front of the car.\n"
                          "Drag any box to move it. Ctrl+click selects more boxes (or takes one out); drag one of "
                          "them to move them all. Ctrl+A selects every pit box. Turn the selected ones with Q / E, "
                          "Ctrl+wheel (Shift+wheel: 1°) or the buttons; F turns them round. Right-click deletes "
                          "added boxes. Ctrl+Z undoes.",
                  wraplength=340, foreground=T.SUBTLE, font=T.FONT_SMALL, justify="left").pack(anchor="w")

        btns = ttk.Frame(s)
        btns.pack(side="bottom", fill="x")
        self.b_save = ttk.Button(btns, text="Save into track…", command=self._save, style="Accent.TButton")
        self.b_save.pack(side="right")
        ttk.Button(btns, text="Close", command=self._close).pack(side="right", padx=8)
        tip(TIPS["pe_save"], self.b_save)

    def _set_enabled(self, on):
        st = "normal" if on else "disabled"
        for b in (self.b_add, self.b_par, self.b_undo, self.b_clear, self.b_save, self.c_grid, self.c_map):
            b.configure(state=st)
        self._update_sel()

    # ---------- loading
    def _load(self):
        try:
            sc = load_scene(self.track, self.layout, log=self.log)
            self._result = (sc, pit_row(sc), grid_row(sc), self._map_picture(sc))
        except BaseException as e:
            self.log(traceback.format_exc())
            self._result = e

    def _map_picture(self, sc):
        """(RGBA picture, extent) of the track's map.png placed in the world, or None.
        Placed by data/map.ini; without one it is lined up with the road (and left out if it doesn't fit)."""
        from .trackmap import MapOverlay, load_map, map_overlay
        try:
            mask, ini, png = load_map(self.track, self.layout)
            if png is None or not mask.any():
                return None
            if ini is not None:
                ov = MapOverlay(mask, *ini, name=os.path.basename(png))
            elif sc.road is not None:
                ov = map_overlay(self.track, self.layout, sc.road, log=self.log)
                if ov is None:
                    return None
            else:
                return None
            import matplotlib.image as mpimg
            img = np.asarray(mpimg.imread(png), np.float32)
            if img.ndim == 2:
                img = np.dstack([img, img, img])
            if img.shape[2] == 3:                 # opaque picture: only the drawn line, not its background
                img = np.dstack([img, mask.astype(np.float32)])
            self.log(f"map: showing {png}")
            return img, list(ov.extent)
        except Exception as e:  # a broken picture: go without it
            self.log(f"map: could not show map.png ({e})")
            return None

    def _wait_load(self):
        if self._result is None:
            self.after(100, self._wait_load)
            return
        if isinstance(self._result, BaseException):
            self.loading.configure(text=f"Could not read the track: {self._result}", foreground=T.ERR)
            return
        self.sc, self.prow, self.grow, self.overlay = self._result
        if self.overlay is None:
            self.c_map.configure(text="Show the track map (map.png): the track has none")
            self.v_map.set(False)
        self.pits = [b.M for b in self.sc.added(PIT)]
        self.starts = [b.M for b in self.sc.added(START)]
        self.v_grid.set(bool(self.starts) or not self.sc.has_ours)
        if self.grow is None:
            self.v_grid.set(False)
        self._sync_starts()
        self.loading.destroy()
        self._make_viewer()
        self._set_enabled(True)
        if self.prow is None or not len(self.prow.s):
            self.b_add.configure(state="disabled")
            self.b_par.configure(state="disabled")
        else:
            self.v_off.set(round((self.prow.depth() + 1.0) * 2) / 2)
            self.v_count.set(min(60, len(self.prow.s)))
        if self.grow is None:
            self.c_grid.configure(state="disabled")
        if self.overlay is None:
            self.c_map.configure(state="disabled")
        self._update_info()

    def _make_viewer(self):
        from .generate import ROAD_CMAP, ZoomImage, preview_surface
        from .viewer import MapViewer
        from matplotlib.colors import ListedColormap
        sc = self.sc
        layers = []
        if sc.road is not None:
            layers.append((preview_surface(sc.road, max_px=100000), ROAD_CMAP, 0.22))
        if sc.pit is not None:
            pm = ListedColormap([(0, 0, 0, 0), PIT_FILL])
            ext = [sc.pit.x0, sc.pit.x0 + sc.pit.nx * sc.pit.cell, sc.pit.z0, sc.pit.z0 + sc.pit.nz * sc.pit.cell]
            layers.append(((sc.pit_mask, ext), pm, 0.45))
        exts = np.array([e for (_, e), _, _ in layers]) if layers else None
        P = np.array([b.xz for b in sc.slots]).reshape(-1, 2)
        if exts is not None:
            ext = [exts[:, 0].min(), exts[:, 1].max(), exts[:, 2].min(), exts[:, 3].max()]
        else:
            ext = [P[:, 0].min() - 200, P[:, 0].max() + 200, P[:, 1].min() - 200, P[:, 1].max() + 200]
        fl = sc.fast_lane
        lane = self.prow.ref.xz if self.prow is not None else None
        pic = self.overlay

        def draw(fig, px):
            ax = fig.add_subplot(111)
            ax._zoom_images = [ZoomImage(ax, occ, e, px=px, cmap=cm, alpha=a, interpolation="nearest")
                               for (occ, e), cm, a in layers]
            if pic is not None and self.v_map.get():     # the map picture itself, in its own colours
                ax.imshow(pic[0], extent=pic[1], origin="lower", interpolation="bilinear", alpha=MAP_ALPHA)
            if fl is not None:
                ax.plot(*fl.xz.T, color="#ff4b2b", lw=1.0, alpha=0.5)
            if lane is not None:
                ax.plot(*lane.T, "--", color="magenta", lw=0.8, alpha=0.6)
            return ax
        self.viewer = MapViewer(self.mapf, draw, ext,
                                caption="Blue = pit lane surface, dashed = middle of the pit lane, "
                                        "red line = the track's AI line" + (", picture = the track's map.png."
                                                                            if pic is not None else "."))
        self.viewer.pack(fill="both", expand=True)
        self.viewer.press_hook = self._on_press
        self.viewer.view_hook = self._draw_overlay
        cv = self.viewer.canvas
        cv.unbind("<Double-Button-1>")              # two quick clicks add two boxes, not 'fit'
        cv.bind("<B1-Motion>", self._on_motion, add="+")
        cv.bind("<ButtonRelease-1>", self._on_release, add="+")
        cv.bind("<Button-3>", self._on_right)
        cv.bind("<Control-MouseWheel>", lambda e: self._wheel_turn(e, STEP))
        cv.bind("<Shift-MouseWheel>", lambda e: self._wheel_turn(e, FINE))
        self.after(150, self._zoom_to_pits)

    def _zoom_to_pits(self):
        pts = [b.xz for b in self.sc.slots if b.kind == PIT] + [M[3, [0, 2]] for M in self.pits]
        if self.prow is not None and not pts:
            pts = list(self.prow.ref.xz)
        if not pts:
            self.viewer.fit()
            return
        P = np.array(pts)
        lo, hi = P.min(0), P.max(0)
        c = (lo + hi) / 2
        self.viewer.zoom_to(float(c[0]), float(c[1]), float(max(hi - lo) / 2 + 60))

    # ---------- model
    def _own(self, kind):
        return self.sc.own(kind)

    def _list(self, kind):
        return self.pits if kind == PIT else self.starts

    def _get(self, ref):
        kind, which, i = ref
        if which == "added":
            return self._list(kind)[i]
        b = self._own(kind)[i]
        return self.moved.get((kind, b.index), b.M)

    def _set(self, ref, M):
        kind, which, i = ref
        if which == "added":
            self._list(kind)[i] = M
        else:
            b = self._own(kind)[i]
            if np.allclose(M, b.M, atol=1e-4):
                self.moved.pop((kind, b.index), None)
            else:
                self.moved[(kind, b.index)] = M

    def _refs(self):
        """Every slot, in drawing order (what is drawn last is on top and is hit first)."""
        out = [(START, "own", i) for i in range(len(self._own(START)))]
        out += [(START, "added", i) for i in range(len(self.starts))]
        out += [(PIT, "own", i) for i in range(len(self._own(PIT)))]
        out += [(PIT, "added", i) for i in range(len(self.pits))]
        return out

    def _valid(self, ref):
        if ref is None:
            return False
        kind, which, i = ref
        n = len(self._list(kind)) if which == "added" else len(self._own(kind))
        return 0 <= i < n

    def _push(self):
        self.undo.append(([M.copy() for M in self.pits], [M.copy() for M in self.starts], dict(self.moved)))
        del self.undo[:-100]

    def _changed(self):
        self.dirty = True
        self._sync_starts()
        self.sels = self._selection()
        self._update_info()
        self._update_sel()
        if self.viewer is not None:
            self._draw_overlay()

    def _sync_starts(self):
        """Grid spots to match: one per pit box. Spots already added (and maybe moved) are kept;
        missing ones continue the track's grid backwards, extra ones are dropped from the back."""
        if self.grow is None:
            self.starts = []
            self.v_grid_info.set("The track has no grid spots (AC_START) to continue.")
            return
        own = self._own(START)
        if not self.v_grid.get():
            self.starts = []
            self.v_grid_info.set(f"The track has {len(own)} grid spots.")
            return
        need = max(0, len(self._own(PIT)) + len(self.pits) - len(own))
        if len(self.starts) > need:
            self.starts = self.starts[:need]
        elif len(self.starts) < need:
            taken = [self._get((START, "own", i))[3, [0, 2]] for i in range(len(own))]
            taken += [M[3, [0, 2]] for M in self.starts]
            self.starts += self.grow.next_poses(need - len(self.starts), taken, directions=(1,))
        msg = f"The track has {len(own)} grid spots"
        if self.starts:
            msg += f"; {len(self.starts)} more are added behind them."
        elif need <= 0:
            msg += ", enough for every pit box."
        if len(self.starts) < need:
            msg += f"\nOnly room for {len(self.starts)} of the {need} needed on the road behind the grid."
        self.v_grid_info.set(msg)

    def _update_info(self):
        own = len(self._own(PIT))
        txt = f"{self.name}: {own} pit boxes in the track"
        txt += f", {len(self.pits)} added = {own + len(self.pits)} cars." if self.pits else "."
        if self.moved:
            txt += f"\n{len(self.moved)} of the track's own boxes / grid spots moved."
        if self.prow is not None and len(self.prow.s) > 1:
            txt += f"\nBoxes are {abs(self.prow.step):.1f} m apart."
        elif self.prow is None:
            txt += "\nNo pit lane surface or boxes to line up with: click to place boxes, Q / E to turn them."
        if self.dirty:
            txt += "\nNot saved yet."
        self.v_info.set(txt)
        self.b_save.configure(text="Save into track…" + (" *" if self.dirty else ""))

    def _labels(self, kind):
        """Numbers of the added slots: the free numbers, given out in order along the row."""
        lst = self._list(kind)
        names = _names([b.index for b in self._own(kind)], len(lst), kind)
        row = self.prow if kind == PIT else self.grow
        if row is None or len(lst) < 2:
            return [n[len(kind):] for n in names]
        s, _ = row.ref.project(np.array([M[3, [0, 2]] for M in lst]))
        order = np.argsort(s * (np.sign(row.step) or 1.0), kind="stable")
        out = [""] * len(lst)
        for rank, i in enumerate(order):
            out[i] = names[rank][len(kind):]
        return out

    def _sorted(self, kind):
        """Added slots in the order their numbers are given out."""
        lst = self._list(kind)
        lab = self._labels(kind)
        return [M for _, M in sorted(zip((int(x) for x in lab), lst), key=lambda t: t[0])]

    def _describe(self, ref):
        kind, which, i = ref
        what = "pit box" if kind == PIT else "grid spot"
        if which == "added":
            return f"Added {what} {self._labels(kind)[i]}."
        b = self._own(kind)[i]
        txt = f"The track's {what} {b.index}"
        if (kind, b.index) in self.moved:
            txt += f": moved (saving changes {os.path.basename(b.src)})."
        else:
            txt += ". Drag or turn it to move it."
        return txt

    def _update_sel(self):
        refs = self._selection()
        if len(refs) == 1:
            self.v_sel.set(self._describe(refs[0]))
        elif refs:
            n_add = sum(r[1] == "added" for r in refs)
            self.v_sel.set(f"{len(refs)} boxes selected ({n_add} added, {len(refs) - n_add} the track's). "
                           f"Drag one of them to move them all; turning turns each where it stands.")
        else:
            self.v_sel.set("Click a box to select it, then drag or turn it. Ctrl+click selects more.")
        st = "normal" if refs else "disabled"
        for b in (self.b_left, self.b_right, self.b_flip):
            b.configure(state=st)
        self.b_del.configure(state="normal" if any(r[1] == "added" for r in refs) else "disabled")
        self.b_reset.configure(state="normal" if self._moved_refs(refs) else "disabled")

    def _moved_refs(self, refs):
        """The track's own slots among refs that have been moved."""
        return [r for r in refs if r[1] == "own" and (r[0], self._own(r[0])[r[2]].index) in self.moved]

    def _pose_at(self, xz, yaw=None, kind=PIT, M_old=None, snap=None):
        """Pose for a slot put down at xz. Pit boxes line up with the row if that option is on;
        yaw None = the row's angle there."""
        row = self.prow if kind == PIT else self.grow
        snap = self.v_snap.get() if snap is None else snap
        if row is not None:
            if kind == PIT and snap:
                M = row.snap(xz)
                return M if yaw is None else with_pose(M, *M[3, :3], yaw)
            if yaw is None:
                yaw = heading(row.snap(xz))
            return row.free(xz, yaw)
        y = M_old[3, 1] if M_old is not None else 0.3
        g = self.sc.road
        if g is not None:
            ix, iz, inside = g._idx(np.atleast_2d(xz))
            if g.occ[iz[0], ix[0]] and inside[0]:
                y = float(g.hmax[iz[0], ix[0]]) + 0.3
        ref = M_old
        if ref is None:
            own = self._own(PIT) or self._own(START)
            ref = own[0].M if own else default_frame()
        return with_pose(ref, xz[0], y, xz[1], heading(ref) if yaw is None else yaw)

    # ---------- actions
    def _auto_add(self):
        if self.prow is None:
            return
        n = self._count()
        taken =[self._get((PIT, "own", i))[3, [0, 2]] for i in range(len(self._own(PIT)))]
        taken += [M[3, [0, 2]] for M in self.pits]
        new = self.prow.next_poses(n, taken)
        if not new:
            messagebox.showinfo("No room", "There is no more room along the pit lane for boxes in line with the "
                                           "row. You can still click on the map to put boxes anywhere.", parent=self)
            return
        self._push()
        self.sels = [(PIT, "added", len(self.pits) + k) for k in range(len(new))]
        self.pits += new
        self._changed()
        if len(new) < n:
            messagebox.showinfo("Pit lane full", f"Only {len(new)} of {n} boxes fit along the pit lane.",
                                parent=self)

    def _count(self):
        try:
            return max(1, int(self.v_count.get()))
        except (tk.TclError, ValueError):
            return 8

    def _add_parallel(self):
        """A new row beside the track's own one, starting next to box 0."""
        row = self.prow
        if row is None or not len(row.s):
            return
        n = self._count()
        try:
            off = max(1.0, float(self.v_off.get()))
        except (tk.TclError, ValueError):
            off = row.depth() + 1.0
        taken = [self._get((PIT, "own", i))[3, [0, 2]] for i in range(len(self._own(PIT)))]
        taken += [M[3, [0, 2]] for M in self.pits]
        side = self.v_side.get()
        tries = ([True] if side != SIDE_BEHIND else []) + ([False] if side != SIDE_LANE else [])
        best, best_lane = [], None
        for lane in tries:
            sign = -row.side_out() if lane else row.side_out()
            # Auto keeps every car on the pit lane surface; "Behind the boxes" chosen by hand only keeps
            # them off the track (garage floors are often not part of the pit lane surface)
            valid = parallel_valid(self.sc, row, lane, on_pit=side != SIDE_BEHIND)
            new = row.parallel_poses(n, sign * off, list(taken), valid=valid)
            if len(new) > len(best):
                best, best_lane = new, lane
            if len(best) >= n:
                break
        if not best:
            msg = ("There is no room for a row beside the track's boxes: the pit lane would get too narrow "
                   "to drive past, or the boxes would be off the pit lane surface or on the track.")
            if side != SIDE_BEHIND:
                msg += ("\n\nIf the garages behind the boxes are open floor, choose Side: Behind the boxes "
                        "(check on the map that the boxes are not inside a wall).")
            messagebox.showinfo("No room", msg, parent=self)
            return
        self._push()
        self.sels = [(PIT, "added", len(self.pits) + k) for k in range(len(best))]   # ready to drag as one
        self.pits += best
        self._changed()
        where = "on the pit lane side" if best_lane else "behind the track's boxes"
        self.log(f"pit editor: added {len(best)} boxes in a parallel row {where}, {off:.1f} m from the row")
        if len(best) < n:
            messagebox.showinfo("Not all fit", f"Only {len(best)} of {n} boxes fit beside the row ({where}).",
                                parent=self)

    def _select(self, ref, add=False):
        """Select ref (None: nothing). add: Ctrl+click, ref joins the selection or leaves it."""
        if add:
            if ref in self.sels:
                self.sels.remove(ref)
            elif self._valid(ref):
                self.sels.append(ref)
        else:
            self.sel = ref if self._valid(ref) else None
        self._update_sel()
        self._draw_overlay()

    def _delete_selected(self):
        refs = self._selection()
        if not refs:
            return
        added = [r for r in refs if r[1] == "added"]
        if not added:
            self.v_sel.set("The track's own boxes can't be deleted, only moved and turned.")
            return
        self._push()
        for kind, _, i in sorted(added, key=lambda r: -r[2]):     # from the back, so the numbers stay right
            del self._list(kind)[i]
        self.sel = None
        self._changed()

    def _reset_selected(self):
        moved = self._moved_refs(self._selection())
        if moved:
            self._push()
            for kind, _, i in moved:
                del self.moved[(kind, self._own(kind)[i].index)]
            self._changed()

    def _clear(self):
        if not self.pits and not self.starts:
            return
        self._push()
        self.pits, self.starts = [], []
        self.sel = None
        self._changed()

    def _undo(self):
        if not self.undo:
            return
        self.pits, self.starts, self.moved = self.undo.pop()
        self.dirty = True
        self._sync_starts()
        self.sels = self._selection()
        self._update_info()
        self._update_sel()
        self._draw_overlay()

    def _turn(self, d):
        """Turn every selected box by d, each where it stands."""
        refs = self._selection()
        if not refs:
            return
        self._push()
        for ref in refs:
            M = self._get(ref)
            self._set(ref, with_pose(M, *M[3, :3], heading(M) + d))
        self._changed()

    def _key_turn(self, e, d):
        if isinstance(e.widget, (ttk.Entry, ttk.Spinbox, tk.Entry, tk.Spinbox)):
            return                          # typing in a box, not turning one
        self._turn(d)

    def _wheel_turn(self, e, d):
        if self._selection():
            self._turn(d if e.delta < 0 else -d)
        return "break"                      # no zooming while turning

    # ---------- mouse
    def _hit(self, sx, sy):
        """The slot under the screen point (the one drawn on top), else None."""
        wx, wz = self.viewer.to_world(sx, sy)
        tol = 5 * self.viewer.scale
        for ref in reversed(self._refs()):
            M = self._get(ref)
            yaw = heading(M)
            r = np.array([wx, wz]) - M[3, [0, 2]]
            a = r @ [np.cos(yaw), np.sin(yaw)]
            b = r @ [-np.sin(yaw), np.cos(yaw)]
            if abs(a) <= CAR_L / 2 + tol and abs(b) <= CAR_W / 2 + tol:
                return ref
        return None

    def _on_press(self, e):
        self.viewer.canvas.focus_set()
        ctrl = bool(e.state & 0x0004)
        ref = self._hit(e.x, e.y)
        if ref is None:
            self._press = (e.x, e.y, ctrl)
            return False
        if ctrl:
            self._select(ref, add=True)
        elif ref not in self.sels:
            self._select(ref)
        if ref not in self.sels:           # Ctrl+click took it out of the selection: nothing to drag
            return True
        self._push()
        start = np.array(self.viewer.to_world(e.x, e.y))
        self._drag = (ref, start, {r: self._get(r).copy() for r in self._selection()}, ctrl)
        self._moved = False
        return True

    def _on_motion(self, e):
        if self._drag is not None:
            ref, start, orig, _ = self._drag
            delta = np.array(self.viewer.to_world(e.x, e.y)) - start
            single = len(orig) == 1
            for r, M0 in orig.items():
                # one box lines up with the row; several keep their places relative to each other
                self._set(r, self._pose_at(M0[3, [0, 2]] + delta, yaw=heading(M0), kind=r[0], M_old=M0,
                                           snap=None if single else False))
            self._moved = True
            self._draw_overlay()
        elif self._press is not None and abs(e.x - self._press[0]) + abs(e.y - self._press[1]) > 4:
            self._press = None             # it is a drag: the map moves, nothing is added

    def _on_release(self, e):
        if self._drag is not None:
            ref, _, orig, ctrl = self._drag
            self._drag = None
            if self._moved:
                self._changed()
            else:
                self.undo.pop()            # a click on a box only selects it
                if not ctrl and len(self.sels) > 1:
                    self._select(ref)      # plain click inside a selection: just that box
            return
        if self._press is not None:
            ctrl = self._press[2]
            self._press = None
            if ctrl:
                return                     # Ctrl+click on empty map keeps the selection
            if self.v_click.get():
                self._push()
                self.pits.append(self._pose_at(np.array(self.viewer.to_world(e.x, e.y))))
                self.sel = (PIT, "added", len(self.pits) - 1)
                self._changed()
            else:
                self._select(None)

    def _on_right(self, e):
        ref = self._hit(e.x, e.y)
        if ref is not None:
            if ref not in self.sels:
                self.sel = ref
            self._delete_selected()

    def _select_all(self, _e=None):
        if isinstance(_e.widget if _e else None, (ttk.Entry, ttk.Spinbox, tk.Entry, tk.Spinbox)):
            return
        self.sels = [r for r in self._refs() if r[0] == PIT]
        self._update_sel()
        self._draw_overlay()
        return "break"

    # ---------- drawing
    def _draw_overlay(self):
        v = self.viewer
        if v is None or v.scale is None:
            return
        cv = v.canvas
        cv.delete("ov")
        show_labels = v.scale < 0.4
        labels = {PIT: self._labels(PIT), START: self._labels(START)}
        style = {(START, "own"): (T.OK, ""), (START, "added"): (T.OK, T.OK),
                 (PIT, "own"): (T.MUTED, ""), (PIT, "added"): (T.ACCENT, T.ACCENT)}
        sel = set(self.sels)
        for ref in self._refs():
            kind, which, i = ref
            M = self._get(ref)
            yaw = heading(M)
            f = np.array([np.cos(yaw), np.sin(yaw)])
            l = np.array([-f[1], f[0]])
            c = M[3, [0, 2]]
            corners = [c + f * a * CAR_L / 2 + l * b * CAR_W / 2 for a, b in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
            sx, sy = v.to_screen(*np.array(corners).T)
            outline, fill = style[(kind, which)]
            selected = ref in sel
            moved = which == "own" and (kind, self._own(kind)[i].index) in self.moved
            if moved:
                outline = T.WARN
            cv.create_polygon(*np.c_[sx, sy].ravel(), outline=T.FG if selected else outline, fill=fill,
                              width=3 if selected else 1.5, tags="ov")
            nx, ny = v.to_screen(*np.array([c, c + f * CAR_L * 0.6]).T)
            cv.create_line(nx[0], ny[0], nx[1], ny[1], fill=T.FG if selected else outline, width=2, tags="ov")
            if show_labels:
                label = labels[kind][i] if which == "added" else str(self._own(kind)[i].index)
                tx, ty = v.to_screen(c[0] - f[0] * CAR_L * 0.2, c[1] - f[1] * CAR_L * 0.2)
                cv.create_text(tx, ty, text=label, fill=T.BG if fill else T.FG, font=T.FONT_SMALL, tags="ov")

    # ---------- save / close
    def _save(self):
        if self.sc is None:
            return
        sc = self.sc
        kn5 = our_kn5(self.layout)
        ini = os.path.relpath(models_ini(self.track, self.layout), self.track)
        ui = ui_track_json(self.track, self.layout)
        total = len(self._own(PIT)) + len(self.pits)
        patched = moved_files(sc, self.moved)
        if not (self.pits or self.starts or sc.has_ours or self.moved):
            messagebox.showinfo("Nothing to save", "No boxes have been added or moved.", parent=self)
            return
        lines = []
        if self.pits or self.starts:
            lines.append(f"{len(self.pits)} pit boxes" + (f" and {len(self.starts)} grid spots" if self.starts else "")
                         + f" will be added ({total} cars in all).")
        elif sc.has_ours:
            lines.append("All added boxes will be removed.")
        if self.moved:
            lines.append(f"{len(self.moved)} of the track's own boxes / grid spots will be moved.")
        lines.append("\nFiles changed in the track folder:")
        if self.pits or self.starts:
            lines.append(f"  • {kn5}  (holds only the added boxes)")
            lines.append(f"  • {ini}  (loads {kn5})")
            if os.path.isfile(ui):
                lines.append(f"  • {os.path.relpath(ui, self.track)}  (pitboxes = {total})")
        elif sc.has_ours:
            lines.append(f"  • {kn5} is deleted and {ini} no longer loads it")
        for fn in patched:
            mb = os.path.getsize(fn) / 1e6
            first = not os.path.exists(fn + BACKUP)
            lines.append(f"  • {os.path.basename(fn)}  (only the moved boxes' positions"
                         + (f"; the original is kept as {os.path.basename(fn)}{BACKUP}, {mb:,.0f} MB)" if first else ")"))
        lines.append("\nThe first time, each original file is kept as '…" + BACKUP + "'.\n"
                     "Close Assetto Corsa and Content Manager's track preview first. Save now?")
        if not messagebox.askyesno("Save pit boxes", "\n".join(lines), parent=self):
            return
        self.configure(cursor="watch")
        self.update_idletasks()
        try:
            save_scene(sc, self._sorted(PIT), self._sorted(START), log=self.log, moved=self.moved)
        except Exception as e:
            messagebox.showerror("Not saved", str(e), parent=self)
            return
        finally:
            self.configure(cursor="")
        for b in sc.slots:                 # the moved ones are now where the file says
            if not b.added and (b.kind, b.index) in self.moved:
                b.M = self.moved[(b.kind, b.index)]
        self.moved = {}
        self.undo = []
        sc.has_ours = bool(self.pits or self.starts)
        self.dirty = False
        self._update_info()
        self._update_sel()
        self._draw_overlay()
        messagebox.showinfo("Saved", f"{self.name} now has {total} pit boxes. Start a session in AC (or "
                                     f"reopen the track in Content Manager) to see them.\n\n"
                                     f"If the AI uses the pits, generate the pit lane again so it covers "
                                     f"the new boxes.", parent=self)

    def _close(self):
        if self.dirty:
            r = messagebox.askyesnocancel("Unsaved changes", "Save the pit box changes into the track before closing?",
                                          parent=self)
            if r is None:
                return
            if r:
                self._save()
                if self.dirty:
                    return
        self.destroy()
