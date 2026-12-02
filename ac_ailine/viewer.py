"""Fast zoom / pan viewer for the generated line (Tk + Pillow).

matplotlib needs 60+ ms to redraw a window-sized map, which feels laggy while dragging.
Here the whole map is rendered once to a large picture; while you scroll or drag, the
visible part of that picture is cropped and scaled (a few ms). When you stop, the visible
area is rendered again at full detail, so it is sharp at any zoom.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import numpy as np
from PIL import Image, ImageTk

from .theme import MAP_BG, MUTED


def render_view(draw, x0, x1, z0, z1, w, h):
    """Render world rect [x0,x1] x [z0,z1] (z down the screen, like the preview) to a w x h image."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    fig = Figure(figsize=(w / 100, h / 100), dpi=100)
    FigureCanvasAgg(fig)
    fig.patch.set_facecolor(MAP_BG)
    ax = draw(fig, max(w, h))
    ax.set_facecolor(MAP_BG)
    ax.set_position([0, 0, 1, 1])
    ax.set_aspect("auto")
    ax.set_xlim(x0, x1)
    ax.set_ylim(z1, z0)            # inverted: z grows downwards on screen
    ax.axis("off")
    fig.canvas.draw()
    img = Image.frombuffer("RGBA", fig.canvas.get_width_height(), fig.canvas.buffer_rgba(), "raw", "RGBA", 0, 1)
    return img.convert("RGB")


class MapViewer(ttk.Frame):
    """Scroll = zoom at the cursor, drag = move, double-click or 'Fit' = whole track."""

    BASE_PX = 4096        # longest side of the pre-rendered whole-track picture
    SHARP_DELAY = 180     # ms after the last scroll/drag before the sharp render

    def __init__(self, parent, draw, ext, caption=""):
        """draw(fig, px) draws the map on a matplotlib Figure and returns its Axes.
        ext = [xmin, xmax, zmin, zmax] of the map in metres."""
        super().__init__(parent)
        self.draw_fn = draw
        self.ext = [float(v) for v in ext]
        bar = ttk.Frame(self)
        bar.pack(side="top", fill="x")
        ttk.Button(bar, text="Fit", width=5, command=self.fit).pack(side="left", padx=(2, 6), pady=2)
        ttk.Label(bar, text="Scroll to zoom, drag to move.  " + caption, foreground=MUTED,
                  wraplength=900, justify="left").pack(side="left", fill="x", expand=True)
        self.canvas = tk.Canvas(self, background=MAP_BG, highlightthickness=0, cursor="fleur")
        self.canvas.pack(side="top", fill="both", expand=True)
        self._photo = None
        self._item = None
        self._base = None           # [(image, metres per pixel)], finest first
        self._sharp = None          # (image, x0, z0, metres per pixel)
        self._after_quick = None
        self._after_sharp = None
        self._drag = None
        self.cx = (self.ext[0] + self.ext[1]) / 2
        self.cz = (self.ext[2] + self.ext[3]) / 2
        self.scale = None           # metres per screen pixel
        self.press_hook = None      # fn(event) -> True: the click is the caller's (no panning)
        self.view_hook = None       # fn() after every redraw: draw canvas items on top of the map
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<MouseWheel>", self._on_wheel)              # Windows / macOS
        self.canvas.bind("<Button-4>", lambda e: self._zoom_at(e.x, e.y, 1 / 1.25))   # Linux
        self.canvas.bind("<Button-5>", lambda e: self._zoom_at(e.x, e.y, 1.25))
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", lambda e: self._schedule_sharp())
        self.canvas.bind("<Double-Button-1>", lambda e: self.fit())

    # ---------- view
    def _size(self):
        return max(self.canvas.winfo_width(), 20), max(self.canvas.winfo_height(), 20)

    def _fit_scale(self):
        w, h = self._size()
        return max((self.ext[1] - self.ext[0]) / w, (self.ext[3] - self.ext[2]) / h) * 1.03

    def fit(self):
        self.cx = (self.ext[0] + self.ext[1]) / 2
        self.cz = (self.ext[2] + self.ext[3]) / 2
        self.scale = self._fit_scale()
        self._redraw()

    def zoom_to(self, cx, cz, r):
        """Centre the view on world (cx, cz), showing at least r metres all round."""
        w, h = self._size()
        self.cx, self.cz = cx, cz
        self.scale = float(np.clip(2 * r / min(w, h), 0.01, self._fit_scale() * 4))
        self._redraw()

    def refresh(self):
        """Draw the map again (after what draw() shows has changed)."""
        self._base = None
        self._redraw()

    def _view(self):
        w, h = self._size()
        return (self.cx - w / 2 * self.scale, self.cz - h / 2 * self.scale, w, h)

    def _ensure_base(self):
        if self._base is None:
            ex, ez = self.ext[1] - self.ext[0], self.ext[3] - self.ext[2]
            m = max(ex, ez) / self.BASE_PX
            img = render_view(self.draw_fn, self.ext[0], self.ext[0] + ex, self.ext[2], self.ext[2] + ez,
                              max(1, int(round(ex / m))), max(1, int(round(ez / m))))
            levels = [(img, m)]                    # pre-shrunk copies: each zoom level scales by < 2x
            while max(levels[-1][0].size) > 600:
                im, mm = levels[-1]
                levels.append((im.reduce(2), mm * 2))
            self._base = levels

    # ---------- events
    def _on_resize(self, _e):
        if self.scale is None:
            self.scale = self._fit_scale()
        self._photo = None
        self._redraw()

    def _on_wheel(self, e):
        self._zoom_at(e.x, e.y, 1 / 1.25 if e.delta > 0 else 1.25)

    def _zoom_at(self, sx, sy, f):
        if self.scale is None:
            return
        w, h = self._size()
        wx = self.cx + (sx - w / 2) * self.scale
        wz = self.cz + (sy - h / 2) * self.scale
        new = float(np.clip(self.scale * f, 0.01, self._fit_scale() * 4))
        self.cx = wx - (sx - w / 2) * new
        self.cz = wz - (sy - h / 2) * new
        self.scale = new
        self._request_quick()

    def _on_press(self, e):
        if self.press_hook is not None and self.press_hook(e):
            self._drag = None
            return
        self._drag = (e.x, e.y, self.cx, self.cz)

    def to_world(self, sx, sy):
        vx0, vz0, _, _ = self._view()
        return vx0 + sx * self.scale, vz0 + sy * self.scale

    def to_screen(self, wx, wz):
        vx0, vz0, _, _ = self._view()
        return (np.asarray(wx) - vx0) / self.scale, (np.asarray(wz) - vz0) / self.scale

    def _on_drag(self, e):
        if not self._drag or self.scale is None:
            return
        x, y, cx, cz = self._drag
        self.cx = cx - (e.x - x) * self.scale
        self.cz = cz - (e.y - y) * self.scale
        self._request_quick()

    # ---------- drawing
    def _request_quick(self):
        if self._after_quick is None:              # coalesce bursts of wheel / motion events
            self._after_quick = self.after_idle(self._quick)

    def _redraw(self):
        self._sharp = None
        self._quick()

    def _paste_scaled(self, frame, img, ix0, iz0, m, vx0, vz0, w, h):
        """Paste the part of img (top-left world ix0,iz0; m metres/pixel) that is in view."""
        s = self.scale
        # visible world rect in img pixels
        u0, v0 = (vx0 - ix0) / m, (vz0 - iz0) / m
        u1, v1 = u0 + w * s / m, v0 + h * s / m
        cu0, cv0 = max(u0, 0), max(v0, 0)
        cu1, cv1 = min(u1, img.width), min(v1, img.height)
        if cu1 <= cu0 or cv1 <= cv0:
            return
        # where that crop lands on screen
        dx0 = int(round((cu0 - u0) * m / s))
        dy0 = int(round((cv0 - v0) * m / s))
        dw = max(1, int(round((cu1 - cu0) * m / s)))
        dh = max(1, int(round((cv1 - cv0) * m / s)))
        resample = Image.Resampling.BILINEAR if m / s < 1 else Image.Resampling.NEAREST
        part = img.resize((dw, dh), resample, box=(cu0, cv0, cu1, cv1))
        frame.paste(part, (dx0, dy0))

    def _quick(self):
        self._after_quick = None
        if self.scale is None:
            return
        self._ensure_base()
        vx0, vz0, w, h = self._view()
        frame = Image.new("RGB", (w, h), MAP_BG)
        base, bm = self._base[0]
        for img, m in self._base:                  # coarsest copy that is still at least as fine as the screen
            if m <= self.scale:
                base, bm = img, m
        self._paste_scaled(frame, base, self.ext[0], self.ext[2], bm, vx0, vz0, w, h)
        if self._sharp is not None:
            img, sx0, sz0, sm = self._sharp
            if 0.25 < sm / self.scale < 4:
                self._paste_scaled(frame, img, sx0, sz0, sm, vx0, vz0, w, h)
        self._show(frame)
        self._schedule_sharp()

    def _schedule_sharp(self):
        if self._after_sharp is not None:
            self.after_cancel(self._after_sharp)
        self._after_sharp = self.after(self.SHARP_DELAY, self._render_sharp)

    def _render_sharp(self):
        self._after_sharp = None
        if self.scale is None:
            return
        vx0, vz0, w, h = self._view()
        if self._sharp is not None and self._sharp[1:] == (vx0, vz0, self.scale) and self._sharp[0].size == (w, h):
            return
        img = render_view(self.draw_fn, vx0, vx0 + w * self.scale, vz0, vz0 + h * self.scale, w, h)
        self._sharp = (img, vx0, vz0, self.scale)
        self._show(img)

    def _show(self, frame):
        if self._photo is None or (self._photo.width(), self._photo.height()) != frame.size:
            self._photo = ImageTk.PhotoImage(frame)
            if self._item is None:
                self._item = self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
            else:
                self.canvas.itemconfigure(self._item, image=self._photo)
        else:
            self._photo.paste(frame)
        if self.view_hook is not None:
            self.view_hook()
