"""Simple window for the AI line generator.

    python -m ac_ailine.gui        (or double-click "AC AI Line Generator.pyw")

Copyright (c) 2026 duongdt011099 - https://github.com/duongdt011099
"""
from __future__ import annotations

import glob
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

from . import __author__, __copyright__, __url__
from . import theme as T

from .generate import (build, draw_preview, preview_caption, install_ai, install_targets, list_layouts, make_parser,
                       preview_surface, save_outputs)

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS = os.path.join(os.path.expanduser("~"), ".ac_ailine_gui.json")
DEFAULT_LAYOUT = "(main layout)"
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")


# ---------------------------------------------------------------- helpers
def find_ac_tracks() -> str:
    """Best guess at <assettocorsa>/content/tracks from Steam's library list."""
    libs = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            steam = winreg.QueryValueEx(k, "SteamPath")[0]
        libs.append(steam)
        vdf = os.path.join(steam, "steamapps", "libraryfolders.vdf")
        if os.path.isfile(vdf):
            libs += [p.replace("\\\\", "\\") for p in re.findall(r'"path"\s+"([^"]+)"', open(vdf, encoding="utf-8").read())]
    except Exception:
        pass
    for d in "CDEFGH":
        libs += [f"{d}:/Program Files (x86)/Steam", f"{d}:/Steam", f"{d}:/SteamLibrary", f"{d}:/Games/Steam"]
    for lib in libs:
        p = os.path.join(lib, "steamapps", "common", "assettocorsa", "content", "tracks")
        if os.path.isdir(p):
            return os.path.normpath(p)
    return ""


def track_names(tracks_dir: str) -> list[str]:
    if not os.path.isdir(tracks_dir):
        return []
    out = []
    for name in os.listdir(tracks_dir):
        full = os.path.join(tracks_dir, name)
        if os.path.isdir(full) and (glob.glob(os.path.join(full, "*.kn5")) or
                                    glob.glob(os.path.join(full, "models*.ini"))):
            out.append(name)
    return sorted(out, key=str.lower)


def nice_track_name(tracks_dir: str, name: str) -> str:
    try:
        j = glob.glob(os.path.join(tracks_dir, name, "ui", "**", "ui_track.json"), recursive=True)
        if j:
            return json.loads(open(j[0], encoding="utf-8-sig").read()).get("name", "") or ""
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------- tooltips
class Tooltip:
    """Small yellow note that appears when the mouse rests on a widget."""

    DELAY = 450   # ms

    def __init__(self, widget, text, wrap=340):
        self.w, self.text, self.wrap = widget, text, wrap
        self.tip = None
        self._after = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e=None):
        self._cancel()
        self._after = self.w.after(self.DELAY, self._show)

    def _cancel(self):
        if self._after is not None:
            self.w.after_cancel(self._after)
            self._after = None

    def _show(self):
        self._after = None
        if self.tip is not None or not self.w.winfo_viewable():
            return
        self.tip = tk.Toplevel(self.w)
        self.tip.wm_overrideredirect(True)
        try:
            self.tip.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(self.tip, text=self.text, justify="left", wraplength=self.wrap, background=T.RAISED,
                 foreground=T.FG, relief="flat", borderwidth=0, padx=10, pady=7,
                 font=("Segoe UI", 9), highlightthickness=1, highlightbackground=T.BORDER).pack()
        self.tip.update_idletasks()
        x = self.w.winfo_rootx() + 16
        y = self.w.winfo_rooty() + self.w.winfo_height() + 4
        tw, th = self.tip.winfo_reqwidth(), self.tip.winfo_reqheight()
        sw, sh = self.w.winfo_screenwidth(), self.w.winfo_screenheight()
        if x + tw > sw - 8:
            x = max(8, sw - tw - 8)
        if y + th > sh - 40:                       # no room below: show above
            y = self.w.winfo_rooty() - th - 4
        self.tip.wm_geometry(f"+{x}+{y}")

    def _hide(self, _e=None):
        self._cancel()
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None


def tip(text, *widgets):
    for w in widgets:
        Tooltip(w, text)


TIPS = {
    "tracks": "Your Assetto Corsa tracks folder (assettocorsa\\content\\tracks). It is found from Steam "
              "automatically; press Browse… if your game is somewhere else. You can also pick a single track folder.",
    "track": "The track to make an AI line for. The grey text underneath is the track's name from its ui_track.json.",
    "layout": "Tracks with several layouts (GP, national, endurance…) have one AI line per layout. "
              "'(main layout)' is the track folder itself.",
    "margin": "How close the centre of the AI car gets to the track edge, in metres (about half a car width).\n"
              "Lower (e.g. 0.9): uses more of the track and the kerbs.\n"
              "Higher: keeps AI cars further from walls and grass. Default 1.2.",
    "wall": "Where a wall or barrier is right at the track edge, the centre of the AI car keeps at least this\n"
            "far from it, in metres (the edge distance above is too close there: 1.2 m from a wall leaves\n"
            "the car's side about 20 cm off it). Higher: more room beside walls, a little slower.\n"
            "0 = off. Default 2.5.",
    "kerbs": "On: kerbs count as track, so the line can use them (as far as 'How far onto kerbs' allows).\n"
             "Off: the track ends where the kerbs start.",
    "reverse": "Make the line for driving the track the other way round (for reverse layouts). "
               "Leave off for normal racing.",
    "pit": "Also build pit_lane.ai from the track's pit lane surface and pit boxes, so AI cars can make pit stops.\n"
           "Off: no pit lane is made, and the track's own pit_lane.ai is left alone when you install.",
    "hints": "Also write ai_hints.ini, which AC applies on top of the line:\n"
             "• brake earlier before the big stops\n• slow down over crests while turning\n"
             "• keep away from walls close to the track edge\n"
             "Every entry has a comment saying why, so you can tweak it by hand.",
    "passes": "Passes that turn the smoothest line into a real racing line: out wide before a corner, "
              "clip the apex, wide on exit.\n0 = only the smoothest line. Default 5; more takes longer and "
              "rarely changes much.",
    "mu": "How much grip the speed estimate assumes: about 1.0 for road tyres, 1.3 for racing slicks, more for "
          "high-downforce cars.\nIt sets the target speeds and braking points written into the line "
          "(and slightly where the line runs).",
    "vmax": "The fastest the AI is told to go on straights. Set it close to the top speed of the cars you race with.",
    "pit_speed": "Speed limit in the pit lane, in km/h.",
    "main_only": "Many tracks mark aprons, run-off and service roads as drivable.\n"
                 "On: the line only uses the surfaces the route actually runs on, plus kerbs.\n"
                 "Off: every drivable surface counts as track.",
    "kerb_w": "How far onto the first kerb the track edge goes, in metres.\n0 = up to the kerb; "
              "0.5 (default) = the AI's wheels just touch the kerbs.",
    "generate": "Build the AI line for this track and layout (usually 1-3 minutes). Nothing in the game is "
                "changed until you press Install.",
    "install": "Copy the generated files into the track. You see the list first, choose which files to install "
               "and whether to keep backups of the ones being replaced.",
    "open_out": "Open the folder with the generated files (and preview.png).",
    "pit_editor": "Add more pit boxes to this track so more cars can race on it. You place them on a map; "
                  "the track's own files stay as they are (the new boxes go in a small extra file).",
    "pe_add": "Add this many boxes continuing the track's own row: same spacing, same angle, same distance "
              "from the pit lane. They go after the last box, then before the first one, until the pit lane "
              "gets narrow or runs out.",
    "pe_parallel": "Add this many boxes as a second row beside the track's own one, starting next to pit box 0: "
                   "each new box sits beside one of the track's boxes, at the same angle and spacing. Use this when "
                   "adding to the end of the row would put cars past the pit lane. Click again for a third row.",
    "pe_side": "Which side of the track's boxes the new row goes on.\n"
               "Lane side: between the boxes and the pit lane, only where the lane stays wide enough to drive past.\n"
               "Behind the boxes: on the garage side, wherever it is off the track. The map doesn't show "
               "walls, so check in AC that no car stands inside a garage wall.\nAuto: on the pit lane surface only, the lane side first, "
               "else the side with more room.",
    "pe_offset": "Distance between the middle of the track's row and the middle of the new row, in metres. "
                 "The starting value is the room one box takes across the row plus 1 m.",
    "pe_map": "Lay the track's own map picture (map.png) over the surfaces, placed with data/map.ini, to see the "
              "real track layout around the pits. Greyed out when the track has no map.png.",
    "pe_click": "On: a click on an empty part of the map adds a box there (dragging still moves the map).\n"
                "Off: clicks only select boxes.",
    "pe_snap": "On: pit boxes you click or drag keep in line with the row (same distance from the pit lane, same angle).\n"
               "Off: they go exactly where you put them, still at the row's angle; turn them with Q / E.",
    "pe_delete": "Delete the selected added boxes / grid spots (also: right-click, or the Delete key). "
                 "The track's own boxes cannot be deleted, only moved and turned.",
    "pe_turn": "Turn the selected boxes 5 degrees either way, or all the way round, each where it stands. "
               "Also: Q / E keys, F, Ctrl + mouse wheel (Shift + wheel turns 1 degree). Ctrl+click selects "
               "more than one box.",
    "pe_reset": "Put the selected boxes of the track's own back where the track had them.",
    "pe_undo": "Undo the last change (Ctrl+Z).",
    "pe_clear": "Remove every added box. Save afterwards to take them out of the track as well.",
    "pe_grid": "A race needs a starting place for every car. On: grid spots are added behind the track's grid, "
               "following its left / right pattern along the AI line, so there is one for every pit box.",
    "pe_save": "Write the changes into the track. You see the list of files first. Added boxes go in a small "
               "extra file; moving the track's own boxes changes only their position in its model file (the "
               "original is kept as a backup). Saving with no added boxes takes earlier ones out again.",
}


# ---------------------------------------------------------------- app
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("AC AI Line Generator")
        T.apply(self)
        self._set_icon()
        self.geometry("1180x760")
        self.minsize(900, 600)
        self.q: queue.Queue = queue.Queue()
        self.worker = None
        self.last = None            # (track_path, layout, ai_path, out_dir)
        self._img = None
        self.cfg = self._load()

        self.v_tracks = tk.StringVar(value=self.cfg.get("tracks") or find_ac_tracks())
        self.v_track = tk.StringVar(value=self.cfg.get("track", ""))
        self.v_layout = tk.StringVar(value=self.cfg.get("layout", ""))
        self.v_margin = tk.DoubleVar(value=self.cfg.get("margin", 1.2))
        self.v_kerbs = tk.BooleanVar(value=self.cfg.get("kerbs", True))
        self.v_reverse = tk.BooleanVar(value=False)
        self.v_pit = tk.BooleanVar(value=self.cfg.get("pit", True))
        self.v_hints = tk.BooleanVar(value=self.cfg.get("hints", True))
        self.v_main_only = tk.BooleanVar(value=self.cfg.get("main_surface", True))
        self.v_pit_speed = tk.DoubleVar(value=self.cfg.get("pit_speed", 70.0))
        self.v_kerb_w = tk.DoubleVar(value=self.cfg.get("kerb_use", 0.5))
        self.v_wall = tk.DoubleVar(value=self.cfg.get("wall_clearance", 2.5))
        self.v_passes = tk.IntVar(value=self.cfg.get("passes", 5))
        self.v_mu = tk.DoubleVar(value=self.cfg.get("mu", 1.3))
        self.v_vmax = tk.DoubleVar(value=self.cfg.get("vmax", 290.0))
        self.v_status = tk.StringVar(value="Pick a track and press Generate.")

        self._build_ui()
        T.dark_titlebar(self)
        self.update_idletasks()             # tall enough for the whole left column (screen permitting)
        need = min(self.winfo_reqheight() + 10, self.winfo_screenheight() - 80)
        if need > 760:
            self.geometry(f"1180x{need}")   # size to restore to when un-maximised
        try:                                 # open maximised (fills the screen, title bar and taskbar kept)
            self.state("zoomed")
        except tk.TclError:
            self.attributes("-zoomed", True)  # Linux
        self._refresh_tracks(keep=True)
        self.after(100, self._pump)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _set_icon(self):
        """App icon for this window, its dialogs and the taskbar."""
        try:   # default= applies it to every dialog too (iconphoto would replace it with a blurry one)
            self.iconbitmap(default=os.path.join(ICON_DIR, "icon.ico"))
        except tk.TclError:
            pass

    # ---------- settings
    def _load(self):
        try:
            return json.load(open(SETTINGS, encoding="utf-8"))
        except Exception:
            return {}

    def _save(self):
        cfg = {"tracks": self.v_tracks.get(), "track": self.v_track.get(), "layout": self.v_layout.get(),
               "margin": self._num(self.v_margin, 1.2), "kerbs": self.v_kerbs.get(),
               "passes": int(self._num(self.v_passes, 5)), "mu": self._num(self.v_mu, 1.3),
               "vmax": self._num(self.v_vmax, 290.0), "pit": self.v_pit.get(), "hints": self.v_hints.get(),
               "main_surface": self.v_main_only.get(),
               "pit_speed": self._num(self.v_pit_speed, 70.0), "kerb_use": self._num(self.v_kerb_w, 0.5),
               "wall_clearance": self._num(self.v_wall, 2.5)}
        try:
            json.dump(cfg, open(SETTINGS, "w", encoding="utf-8"), indent=1)
        except Exception:
            pass

    @staticmethod
    def _num(var, default):
        try:
            return float(var.get())
        except (tk.TclError, ValueError):
            return default

    def _close(self):
        self._save()
        self.destroy()

    # ---------- layout
    def _build_ui(self):
        pad = dict(padx=6, pady=3)
        left = ttk.Frame(self, padding=8)
        left.pack(side="left", fill="y")
        right = ttk.Frame(self, padding=(0, 8, 8, 8))
        right.pack(side="left", fill="both", expand=True)

        f = ttk.LabelFrame(left, text="1. Track", padding=6)
        f.pack(fill="x")
        l1 = ttk.Label(f, text="AC tracks folder")
        l1.grid(row=0, column=0, sticky="w", **pad)
        e = ttk.Entry(f, textvariable=self.v_tracks, width=34)
        e.grid(row=1, column=0, sticky="we", **pad)
        e.bind("<FocusOut>", lambda _e: self._refresh_tracks())
        e.bind("<Return>", lambda _e: self._refresh_tracks())
        b = ttk.Button(f, text="Browse…", command=self._browse)
        b.grid(row=1, column=1, **pad)
        tip(TIPS["tracks"], l1, e, b)
        l2 = ttk.Label(f, text="Track")
        l2.grid(row=2, column=0, sticky="w", **pad)
        self.cb_track = ttk.Combobox(f, textvariable=self.v_track, state="readonly", width=34, height=25)
        self.cb_track.grid(row=3, column=0, columnspan=2, sticky="we", **pad)
        self.cb_track.bind("<<ComboboxSelected>>", lambda _e: self._refresh_layouts())
        self.lbl_name = ttk.Label(f, text="", style="Muted.TLabel")
        self.lbl_name.grid(row=4, column=0, columnspan=2, sticky="w", padx=6)
        tip(TIPS["track"], l2, self.cb_track)
        l3 = ttk.Label(f, text="Layout")
        l3.grid(row=5, column=0, sticky="w", **pad)
        self.cb_layout = ttk.Combobox(f, textvariable=self.v_layout, state="readonly", width=34)
        self.cb_layout.grid(row=6, column=0, columnspan=2, sticky="we", **pad)
        tip(TIPS["layout"], l3, self.cb_layout)

        f = ttk.LabelFrame(left, text="2. Options", padding=6)
        f.pack(fill="x", pady=8)
        ttk.Label(f, text="Rest the mouse on an option to see what it does.", foreground=T.SUBTLE,
                  font=("Segoe UI", 8)).grid(row=0, column=0, columnspan=2, sticky="w", padx=6)
        self._spin(f, 1, "Distance from track edge (m)", self.v_margin, 0.5, 3.0, 0.1, TIPS["margin"])

        def check(parent, row, text, var, key, **gp):
            c = ttk.Checkbutton(parent, text=text, variable=var)
            c.grid(row=row, column=0, columnspan=2, sticky="w", **(gp or pad))
            tip(TIPS[key], c)
            return c
        check(f, 2, "Kerbs count as track", self.v_kerbs, "kerbs")
        check(f, 3, "Drive the other way (reverse layout)", self.v_reverse, "reverse")
        check(f, 4, "Also make the pit lane (pit_lane.ai)", self.v_pit, "pit")
        check(f, 5, "Also make AI hints (ai_hints.ini: braking, crests, walls)", self.v_hints, "hints")
        adv = ttk.LabelFrame(f, text="Advanced", padding=4, style="Sub.TLabelframe")
        adv.grid(row=6, column=0, columnspan=2, sticky="we", pady=(6, 0))
        self._spin(adv, 0, "Wide-line passes (0 = smooth line)", self.v_passes, 0, 10, 1, TIPS["passes"])
        self._spin(adv, 1, "Grip (mu)", self.v_mu, 0.6, 2.5, 0.05, TIPS["mu"])
        self._spin(adv, 2, "Top speed (km/h)", self.v_vmax, 100, 400, 5, TIPS["vmax"])
        self._spin(adv, 3, "Pit lane speed (km/h)", self.v_pit_speed, 30, 120, 5, TIPS["pit_speed"])
        check(adv, 4, "Race only on the surfaces the route uses (ignore aprons / run-off)", self.v_main_only,
              "main_only", padx=6, pady=3)
        self._spin(adv, 5, "How far onto kerbs (m)", self.v_kerb_w, 0.0, 3.0, 0.25, TIPS["kerb_w"])
        self._spin(adv, 6, "Distance from walls (m)", self.v_wall, 0.0, 6.0, 0.25, TIPS["wall"])

        f = ttk.LabelFrame(left, text="3. Run", padding=6)
        f.pack(fill="x")
        self.b_gen = ttk.Button(f, text="Generate", command=self._generate, style="Accent.TButton")
        self.b_gen.pack(fill="x", **pad)
        self.b_inst = ttk.Button(f, text="Install into AC…", command=self._install, state="disabled")
        self.b_inst.pack(fill="x", **pad)
        row = ttk.Frame(f)              # two buttons side by side: keeps the column short enough
        row.pack(fill="x")
        row.columnconfigure((0, 1), weight=1, uniform="b")
        self.b_open = ttk.Button(row, text="Open output folder", command=self._open_out, state="disabled")
        self.b_open.grid(row=0, column=0, sticky="we", **pad)
        self.b_pits = ttk.Button(row, text="Add pit boxes…", command=self._pit_editor)
        self.b_pits.grid(row=0, column=1, sticky="we", **pad)
        tip(TIPS["pit_editor"], self.b_pits)
        tip(TIPS["generate"], self.b_gen)
        tip(TIPS["install"], self.b_inst)
        tip(TIPS["open_out"], self.b_open)
        self.pb = ttk.Progressbar(f, mode="determinate", value=0)   # empty until Generate
        self.pb.pack(fill="x", **pad)
        ttk.Label(left, textvariable=self.v_status, wraplength=300, foreground=T.FG).pack(fill="x", pady=6)

        self._credit(left)

        nb = ttk.Notebook(right)
        nb.pack(fill="both", expand=True)
        self.nb = nb
        pv = ttk.Frame(nb)
        nb.add(pv, text="Preview")
        self.pv = pv
        self._pv_fig = None
        self._pv_data = None
        self.pv_hint = ttk.Label(pv, text="The generated line shows here. Scroll to zoom at the cursor, "
                                          "drag to move, Home on the toolbar resets the view.",
                                 foreground=T.SUBTLE)
        self.pv_hint.pack(pady=20)
        lg = ttk.Frame(nb)
        nb.add(lg, text="Log")
        self.txt = tk.Text(lg, wrap="word", font=("Consolas", 9), state="disabled")
        T.style_text(self.txt)
        sb = ttk.Scrollbar(lg, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(fill="both", expand=True)
        self.nb.select(1)

    def _credit(self, parent):
        """Footer card: app icon, name and the author's copyright with a GitHub link."""
        card = tk.Frame(parent, background=T.SURFACE, highlightthickness=1, highlightbackground=T.BORDER)
        card.pack(side="bottom", fill="x", pady=(8, 0))
        try:
            from PIL import Image, ImageTk
            im = Image.open(os.path.join(ICON_DIR, "icon.png")).resize((34, 34), Image.LANCZOS)
            self._credit_icon = ImageTk.PhotoImage(im)
            tk.Label(card, image=self._credit_icon, background=T.SURFACE).pack(side="left", padx=(10, 8), pady=8)
        except Exception:
            pass
        txt = tk.Frame(card, background=T.SURFACE)
        txt.pack(side="left", fill="x", expand=True, pady=8)
        tk.Label(txt, text="AC AI Line Generator", background=T.SURFACE, foreground=T.FG,
                 font=T.FONT_BOLD).pack(anchor="w")
        row = tk.Frame(txt, background=T.SURFACE)
        row.pack(anchor="w")
        tk.Label(row, text=__copyright__ + "  ·  ", background=T.SURFACE, foreground=T.SUBTLE,
                 font=T.FONT_SMALL).pack(side="left")
        link = tk.Label(row, text="GitHub ↗", background=T.SURFACE, foreground=T.LINK, cursor="hand2",
                        font=T.FONT_SMALL)
        link.pack(side="left")
        link.bind("<Button-1>", lambda _e: webbrowser.open(__url__))
        link.bind("<Enter>", lambda _e: link.configure(font=T.FONT_SMALL + ("underline",)))
        link.bind("<Leave>", lambda _e: link.configure(font=T.FONT_SMALL))
        tip(f"Made by {__author__}. Opens {__url__} for updates and to report problems.", link)

    def _spin(self, parent, row, label, var, lo, hi, inc, help_text=None):
        lb = ttk.Label(parent, text=label)
        lb.grid(row=row, column=0, sticky="w", padx=6, pady=3)
        sp = ttk.Spinbox(parent, textvariable=var, from_=lo, to=hi, increment=inc, width=7)
        sp.grid(row=row, column=1, sticky="e", padx=6, pady=3)
        if help_text:
            tip(help_text, lb, sp)

    # ---------- track lists
    def _browse(self):
        d = filedialog.askdirectory(title="Choose assettocorsa\\content\\tracks (or one track folder)",
                                    initialdir=self.v_tracks.get() or "C:/")
        if not d:
            return
        d = os.path.normpath(d)
        # accept a single track folder too
        if not track_names(d) and (glob.glob(os.path.join(d, "*.kn5")) or glob.glob(os.path.join(d, "models*.ini"))):
            self.v_tracks.set(os.path.dirname(d))
            self.v_track.set(os.path.basename(d))
            self._refresh_tracks(keep=True)
        else:
            self.v_tracks.set(d)
            self._refresh_tracks()

    def _refresh_tracks(self, keep=False):
        names = track_names(self.v_tracks.get())
        self.cb_track["values"] = names
        if not names:
            self.v_status.set("No tracks found. Browse to assettocorsa\\content\\tracks.")
        if not (keep and self.v_track.get() in names):
            self.v_track.set(names[0] if names else "")
        self._refresh_layouts(keep=keep)

    def _refresh_layouts(self, keep=False):
        t = self.v_track.get()
        path = os.path.join(self.v_tracks.get(), t)
        self.lbl_name.configure(text=nice_track_name(self.v_tracks.get(), t) if t else "")
        lay = list_layouts(path) if t and os.path.isdir(path) else []
        has_default = os.path.isfile(os.path.join(path, "models.ini")) or os.path.isdir(os.path.join(path, "data"))
        vals = ([DEFAULT_LAYOUT] if has_default or not lay else []) + lay
        self.cb_layout["values"] = vals
        if not (keep and self.v_layout.get() in vals):
            self.v_layout.set(vals[0] if vals else "")

    # ---------- logging / thread plumbing
    def log(self, msg):
        self.q.put(("log", str(msg)))

    def _pump(self):
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.txt.configure(state="normal")
                    self.txt.insert("end", val + "\n")
                    self.txt.see("end")
                    self.txt.configure(state="disabled")
                    line = val.strip().splitlines()[-1] if val.strip() else ""
                    if line:
                        self.v_status.set(line[:160])
                elif kind == "call":
                    val()
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def _on_main(self, fn):
        """Run fn on the Tk thread and wait for its result (called from the worker)."""
        box, ev = {}, threading.Event()

        def run():
            try:
                box["v"] = fn()
            finally:
                ev.set()
        self.q.put(("call", run))
        ev.wait()
        return box.get("v")

    # ---------- junction question
    def _ask_junctions(self, js, pic, draw=None, ext=None):
        return self._on_main(lambda: JunctionDialog(self, js, pic, draw, ext).result)

    # ---------- actions
    def _generate(self):
        if self.worker and self.worker.is_alive():
            return
        t = self.v_track.get()
        if not t:
            messagebox.showwarning("No track", "Choose a track first.")
            return
        track = os.path.join(self.v_tracks.get(), t)
        layout = self.v_layout.get()
        layout = None if layout in ("", DEFAULT_LAYOUT) else layout
        out = os.path.join(APP_DIR, "ai_out", t + (f"_{layout}" if layout else ""))
        argv = [track, "--out", out, "--margin", str(self._num(self.v_margin, 1.2)),
                "--refine-passes", str(int(self._num(self.v_passes, 5))),
                "--mu", str(self._num(self.v_mu, 1.3)), "--vmax", str(self._num(self.v_vmax, 290))]
        if layout:
            argv += ["--layout", layout]
        if not self.v_kerbs.get():
            argv.append("--no-kerbs")
        if self.v_reverse.get():
            argv.append("--reverse")
        if not self.v_pit.get():
            argv.append("--no-pit")
        if not self.v_hints.get():
            argv.append("--no-hints")
        if not self.v_main_only.get():
            argv.append("--all-surfaces")
        argv += ["--pit-speed", str(self._num(self.v_pit_speed, 70.0)),
                 "--kerb-width", str(self._num(self.v_kerb_w, 0.5)),
                 "--wall-clearance", str(self._num(self.v_wall, 2.5))]
        args = make_parser().parse_args(argv)
        self._save()
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")
        self.nb.select(1)
        self.b_gen.configure(state="disabled")
        self.b_inst.configure(state="disabled")
        self.pb.configure(mode="indeterminate")
        self.pb.start(12)
        self.log(f"Generating {t}" + (f" / {layout}" if layout else "") + " …")

        def work():
            ok = False
            try:
                geo, grid, cl, cxz, wl, wr, rl = build(args, log=self.log, ask=self._ask_junctions)
                pit_xz = save_outputs(args, grid, cl, cxz, wl, wr, rl, log=self.log, geo=geo)
                occ, ext = preview_surface(grid, max_px=100000)   # full resolution, cut per view
                self._pv_data = (occ, ext, cxz, wl, wr, cl.closed, rl, pit_xz)
                del grid
                self.last = (track, layout, os.path.join(out, "fast_lane.ai"), out)
                ok = True
                self.log("Done. Check the preview, then press 'Install into AC'.")
            except SystemExit as e:
                self.log(str(e))
            except BaseException:
                self.log(traceback.format_exc())
                self.log("ERROR - see the log above.")
            self.q.put(("call", lambda: self._finished(ok)))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _finished(self, ok):
        self.pb.stop()
        self.pb.configure(mode="determinate", value=0)
        self.b_gen.configure(state="normal")
        if ok:
            self.b_inst.configure(state="normal")
            self.b_open.configure(state="normal")
            self.nb.select(0)
            self._show_preview()
        else:
            messagebox.showerror("Failed", self.v_status.get() or "Generation failed - see the Log tab.")

    def _show_preview(self):
        """Show the result as a live figure: mouse wheel zooms at the cursor, drag pans."""
        if not self._pv_data:
            return
        if self._pv_fig is not None:
            self._pv_fig.destroy()
            self._pv_fig = None
        self.pv_hint.pack_forget()
        occ, ext, cxz, wl, wr, closed, rl, pit_xz = self._pv_data
        from .viewer import MapViewer
        self._pv_fig = MapViewer(
            self.pv, lambda fig, px: draw_preview(fig, occ, ext, cxz, wl, wr, closed, rl, pit_xz, zoom_px=px),
            ext, caption=preview_caption(rl, pit_xz))
        self._pv_fig.pack(fill="both", expand=True)

    def _install(self):
        if not self.last:
            return
        track, layout, _, out = self.last
        name = nice_track_name(self.v_tracks.get(), os.path.basename(track)) or os.path.basename(track)
        InstallDialog(self, track, layout, out, name, self.log)

    def _pit_editor(self):
        t = self.v_track.get()
        if not t:
            messagebox.showwarning("No track", "Choose a track first.")
            return
        track = os.path.join(self.v_tracks.get(), t)
        layout = self.v_layout.get()
        layout = None if layout in ("", DEFAULT_LAYOUT) else layout
        from .piteditor import PitEditor
        PitEditor(self, track, layout, nice_track_name(self.v_tracks.get(), t) or t, self.log)

    def _open_out(self):
        if self.last:
            os.startfile(self.last[3])


FILE_INFO = {
    "fast_lane.ai": "The racing line the AI drives",
    "pit_lane.ai": "The pit lane the AI uses for pit stops",
    "side_l.csv": "Left track edge (keeps AI on the track)",
    "side_r.csv": "Right track edge (keeps AI on the track)",
    "ai_hints.ini": "Braking, crest and wall hints for the AI",
}


class InstallDialog(tk.Toplevel):
    """Shows which files go where, lets the user pick files and backups, installs, and says what happened."""

    def __init__(self, parent, track, layout, out, name, log):
        super().__init__(parent)
        self.title("Install AI line")
        self.transient(parent)
        self.resizable(False, False)
        self.track, self.layout, self.out, self.log = track, layout, out, log
        self.base = os.path.join(track, layout) if layout else track
        self.targets = install_targets(track, layout, out)
        self.configure(padx=18, pady=14)

        ttk.Label(self, text=f"Install the new AI line into {name}" + (f"  ({layout})" if layout else ""),
                  font=T.FONT_TITLE).pack(anchor="w")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(2, 10))
        ttk.Label(row, text=self.base, style="Muted.TLabel").pack(side="left")
        lk = ttk.Label(row, text="Open folder", foreground=T.LINK, cursor="hand2")
        lk.pack(side="left", padx=10)
        lk.bind("<Button-1>", lambda _e: self._open_folder())

        self.body = ttk.Frame(self)
        self.body.pack(fill="x")
        self.btns = ttk.Frame(self)
        self.btns.pack(fill="x", pady=(14, 0))
        self._choose_view()

        self.bind("<Escape>", lambda _e: self.destroy())
        self.update_idletasks()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        self.geometry(f"+{px + max(0, (pw - self.winfo_reqwidth()) // 2)}+{py + max(0, (ph - self.winfo_reqheight()) // 3)}")
        T.dark_titlebar(self)
        self.grab_set()
        self.focus_set()

    # ---------- step 1: choose
    def _choose_view(self):
        for w in (*self.body.winfo_children(), *self.btns.winfo_children()):
            w.destroy()
        files = ttk.LabelFrame(self.body, text="Files", padding=(10, 6))
        files.pack(fill="x")
        self.sel = {}
        replaced = 0
        for i, (src, dst) in enumerate(self.targets):
            fname = os.path.basename(dst)
            v = tk.BooleanVar(value=True)
            v.trace_add("write", lambda *_: self._update_button())
            self.sel[fname] = v
            sub = os.path.relpath(dst, self.base)
            ttk.Checkbutton(files, text=sub, variable=v).grid(row=i, column=0, sticky="w", pady=3)
            ttk.Label(files, text=FILE_INFO.get(fname, ""), foreground=T.MUTED).grid(
                row=i, column=1, sticky="w", padx=(12, 18))
            if os.path.exists(dst):
                replaced += 1
                when = time.strftime("%d %b %Y %H:%M", time.localtime(os.path.getmtime(dst)))
                st, col = f"replaces current file ({when})", T.WARN
            else:
                st, col = "new file", T.OK
            ttk.Label(files, text=st, foreground=col).grid(row=i, column=2, sticky="w")
        self.replaced = replaced

        self.v_backup = tk.BooleanVar(value=True)
        if replaced:
            bk = ttk.Frame(self.body)
            bk.pack(fill="x", pady=(12, 0))
            c = ttk.Checkbutton(bk, text=f"Keep a backup of the {replaced} file{'s' if replaced > 1 else ''} "
                                         f"being replaced (recommended)", variable=self.v_backup)
            c.pack(anchor="w")
            stamp = time.strftime("%Y%m%d-%H%M%S")
            ttk.Label(bk, text=f"The old file stays next to the new one, e.g. fast_lane.ai.bak-{stamp}. "
                               f"To undo, delete the new file and remove '.bak-…' from the old one's name.",
                      foreground=T.SUBTLE, wraplength=560, font=("Segoe UI", 8)).pack(anchor="w", padx=(22, 0))
            tip("Without a backup the track's current files are overwritten for good. If they are the track's "
                "original AI files, you can only get them back by reinstalling the track (or Steam's "
                "'Verify integrity of game files' for Kunos tracks).", c)
        ttk.Label(self.body, text="Close Assetto Corsa (and Content Manager's track preview) before installing.",
                  foreground=T.SUBTLE, font=("Segoe UI", 8)).pack(anchor="w", pady=(10, 0))
        self.err = ttk.Label(self.body, text="", foreground=T.ERR, wraplength=560)
        self.err.pack(anchor="w")

        self.b_ok = ttk.Button(self.btns, text="Install", command=self._do_install, default="active",
                               style="Accent.TButton")
        self.b_ok.pack(side="right")
        ttk.Button(self.btns, text="Cancel", command=self.destroy).pack(side="right", padx=8)
        self.bind("<Return>", lambda _e: self._do_install())
        self._update_button()

    def _update_button(self):
        n = sum(v.get() for v in self.sel.values())
        self.b_ok.configure(text=f"Install {n} file{'s' if n != 1 else ''}", state="normal" if n else "disabled")

    # ---------- step 2: install, then say what happened
    def _do_install(self):
        only = {f for f, v in self.sel.items() if v.get()}
        if not only:
            return
        backups = {}
        try:
            done = install_ai(self.track, self.layout, self.out, self.log, backup=self.v_backup.get(),
                              only=only, backups=backups)
        except Exception as e:
            self.err.configure(text=f"Not installed: {e}")
            return
        self._done_view(done, backups)

    def _done_view(self, done, backups):
        self.unbind("<Return>")
        for w in (*self.body.winfo_children(), *self.btns.winfo_children()):
            w.destroy()
        ttk.Label(self.body, text=f"✔  Installed {len(done)} file{'s' if len(done) != 1 else ''}",
                  foreground=T.OK, font=("Segoe UI", 11, "bold")).pack(anchor="w")
        box = ttk.Frame(self.body, padding=(22, 4, 0, 0))
        box.pack(fill="x")
        for dst in done:
            line = os.path.relpath(dst, self.base)
            if dst in backups:
                line += f"      (old one kept as {os.path.basename(backups[dst])})"
            ttk.Label(box, text=line).pack(anchor="w")
        ttk.Label(self.body, text="Start a practice session with AI cars to try it.", foreground=T.MUTED).pack(
            anchor="w", pady=(10, 0))
        ttk.Button(self.btns, text="Close", command=self.destroy, default="active",
                   style="Accent.TButton").pack(side="right")
        ttk.Button(self.btns, text="Open track folder", command=self._open_folder).pack(side="right", padx=8)
        self.bind("<Return>", lambda _e: self.destroy())

    def _open_folder(self):
        try:
            os.startfile(self.base)
        except Exception:
            pass


class JunctionDialog(tk.Toplevel):
    """Shows the road splits on a fast zoomable map and asks A or B for each.
    The junction list scrolls sideways; 'Show' zooms the map to that junction."""

    def __init__(self, parent, js, pic, draw=None, ext=None):
        super().__init__(parent)
        self.title("Road splits - choose the route")
        self.transient(parent)
        self.js = js
        self.result = "".join(j.suggest or "A" for j in js)
        self._img = None
        self.viewer = None
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{int(sw * 0.85)}x{int(sh * 0.85)}+{int(sw * 0.07)}+{int(sh * 0.04)}")

        # controls first (packed at the bottom) so they stay visible at any window size
        bottom = ttk.Frame(self, padding=6)
        bottom.pack(side="bottom", fill="x")
        has_map = any(j.map_cov is not None for j in js)
        ttk.Label(bottom, text="A = orange solid line, B = blue dashed line."
                               + ("   Green = the track's own map (map.png): pick the branch it covers." if has_map else "")
                               + "   Press Show (or click a junction's name) to zoom to it.").pack(pady=(0, 4))
        self._build_list(bottom)
        btns = ttk.Frame(bottom)
        btns.pack(pady=(4, 0))
        ttk.Button(btns, text="Whole track", command=self._fit).pack(side="left", padx=4)
        ttk.Button(btns, text="OK", command=self._ok, style="Accent.TButton").pack(side="left", padx=4)

        shown = False
        if draw is not None and ext is not None:
            try:
                from .viewer import MapViewer
                self.viewer = MapViewer(self, draw, ext, caption="Red circles = road splits (numbers as below).")
                self.viewer.pack(side="top", fill="both", expand=True)
                shown = True
            except Exception as e:  # fall back to the saved picture
                ttk.Label(self, text=f"(zoomable view unavailable: {e})").pack(side="top")
        if not shown and pic and os.path.isfile(pic):
            try:
                img = tk.PhotoImage(file=pic)
                f = max(1, -(-img.width() // (sw - 120)), -(-img.height() // (sh - 260)))
                self._img = img.subsample(f, f) if f > 1 else img
                ttk.Label(self, image=self._img).pack(side="top", padx=8, pady=8)
            except tk.TclError:
                pass
        self.protocol("WM_DELETE_WINDOW", self._ok)
        T.dark_titlebar(self)
        self.grab_set()
        self.wait_window(self)

    def _build_list(self, parent):
        """One small box per junction in a row that scrolls sideways when it is wider than the window."""
        outer = ttk.Frame(parent)
        outer.pack(fill="x")
        cv = tk.Canvas(outer, highlightthickness=0, height=10, background=T.BG)
        sb = ttk.Scrollbar(outer, orient="horizontal", command=cv.xview)
        cv.configure(xscrollcommand=sb.set)
        cv.pack(side="top", fill="x")
        row = ttk.Frame(cv)
        win = cv.create_window(0, 0, anchor="nw", window=row)

        def relayout(_e=None):
            cv.configure(scrollregion=(0, 0, row.winfo_reqwidth(), row.winfo_reqheight()),
                         height=row.winfo_reqheight())
            wide = row.winfo_reqwidth() > cv.winfo_width()
            # centre the row when it fits; show the scrollbar only when it does not
            cv.coords(win, 0 if wide else (cv.winfo_width() - row.winfo_reqwidth()) // 2, 0)
            if wide and not sb.winfo_ismapped():
                sb.pack(side="top", fill="x")
            elif not wide and sb.winfo_ismapped():
                sb.pack_forget()
        row.bind("<Configure>", relayout)
        cv.bind("<Configure>", relayout)

        def wheel(e):          # mouse wheel over the list scrolls it sideways
            if row.winfo_reqwidth() > cv.winfo_width():
                cv.xview_scroll(-1 if (getattr(e, "delta", 0) > 0 or e.num == 4) else 1, "units")
            return "break"

        def bind_wheel(w):
            w.bind("<MouseWheel>", wheel)
            w.bind("<Shift-MouseWheel>", wheel)
            w.bind("<Button-4>", wheel)
            w.bind("<Button-5>", wheel)
            for c in w.winfo_children():
                bind_wheel(c)

        self.vars = []
        for j in self.js:
            v = tk.StringVar(value=j.suggest or "A")
            self.vars.append(v)
            title = ttk.Label(row, text=f"Junction {j.id}", foreground=T.ACCENT, cursor="hand2",
                              font=("TkDefaultFont", 9, "bold"))
            fr = ttk.LabelFrame(row, labelwidget=title, padding=4)
            fr.pack(side="left", padx=4, pady=2)
            title.bind("<Button-1>", lambda e, j=j: self._show(j))
            tag = {k: "  - on the map" if j.suggest == k else "" for k in "AB"}
            ttk.Radiobutton(fr, text=f"A (orange){tag['A']}", variable=v, value="A").pack(anchor="w")
            ttk.Radiobutton(fr, text=f"B (blue){tag['B']}", variable=v, value="B").pack(anchor="w")
            ttk.Button(fr, text="Show", width=6, command=lambda j=j: self._show(j)).pack(anchor="w", pady=(2, 0))
        bind_wheel(cv)

    def _show(self, j):
        if self.viewer is not None:
            w = j.where if j.where is not None else j.center
            self.viewer.zoom_to(float(w[0]), float(w[1]), j.radius)

    def _fit(self):
        if self.viewer is not None:
            self.viewer.fit()

    def _ok(self):
        self.result = "".join(v.get() for v in self.vars)
        self.destroy()


def main():
    try:  # sharp text on high-DPI Windows screens
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:  # taskbar shows this app's icon instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{__author__}.ac_ailine.gui")
    except Exception:
        pass
    App().mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
