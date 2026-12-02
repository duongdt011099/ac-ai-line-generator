"""Dark theme for the window (ttk 'clam' restyled), shared by the main window, dialogs and map views.

Copyright (c) 2026 duongdt011099 - https://github.com/duongdt011099
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# palette (matches the app icon: deep blue-grey with a racing-red accent)
BG = "#141922"          # window
SURFACE = "#1b212d"     # panels / group boxes
FIELD = "#232a38"       # entries, lists, log
RAISED = "#2a3244"      # buttons
HOVER = "#343e53"
BORDER = "#323b4d"
FG = "#e6e9ef"
MUTED = "#a3abba"
SUBTLE = "#6f7a8e"
ACCENT = "#ef5a3c"
ACCENT_HOVER = "#ff7152"
ACCENT_DOWN = "#d4492e"
LINK = "#6cb2ff"
OK = "#4fd08c"
WARN = "#f2a53b"
ERR = "#ff6b6b"
MAP_BG = "#11151d"      # behind the zoomable maps

FONT = ("Segoe UI", 9)
FONT_SMALL = ("Segoe UI", 8)
FONT_BOLD = ("Segoe UI Semibold", 9)
FONT_TITLE = ("Segoe UI Semibold", 12)


def apply(root: tk.Misc):
    """Style every ttk widget and the classic Tk ones (Text, Canvas, Toplevel, combobox lists)."""
    s = ttk.Style(root)
    s.theme_use("clam")
    root.configure(background=BG)
    for pat, val in (("*Toplevel.background", BG), ("*Background", BG), ("*Foreground", FG),
                     ("*Font", FONT),
                     ("*TCombobox*Listbox.background", FIELD), ("*TCombobox*Listbox.foreground", FG),
                     ("*TCombobox*Listbox.selectBackground", ACCENT),
                     ("*TCombobox*Listbox.selectForeground", "white"),
                     ("*TCombobox*Listbox.font", FONT), ("*TCombobox*Listbox.borderWidth", 0)):
        root.option_add(pat, val)

    s.configure(".", background=BG, foreground=FG, fieldbackground=FIELD, bordercolor=BORDER,
                darkcolor=BG, lightcolor=BG, troughcolor=FIELD, focuscolor=ACCENT,
                selectbackground=ACCENT, selectforeground="white", insertcolor=FG, font=FONT,
                arrowcolor=MUTED)
    s.map(".", foreground=[("disabled", SUBTLE)])

    s.configure("TFrame", background=BG)
    s.configure("Card.TFrame", background=SURFACE)
    s.configure("TLabel", background=BG, foreground=FG)
    s.configure("Card.TLabel", background=SURFACE)
    for name, col in (("Muted", MUTED), ("Subtle", SUBTLE), ("Link", LINK), ("Ok", OK), ("Warn", WARN),
                      ("Err", ERR), ("Accent", ACCENT)):
        s.configure(f"{name}.TLabel", foreground=col)
    s.configure("Small.TLabel", foreground=SUBTLE, font=FONT_SMALL)
    s.configure("Title.TLabel", font=FONT_TITLE)

    s.configure("TLabelframe", background=BG, bordercolor=BORDER, relief="solid", borderwidth=1,
                lightcolor=BG, darkcolor=BG)
    s.configure("TLabelframe.Label", background=BG, foreground=ACCENT, font=FONT_BOLD)
    s.configure("Sub.TLabelframe.Label", background=BG, foreground=MUTED, font=FONT_BOLD)

    s.configure("TButton", background=RAISED, foreground=FG, bordercolor=BORDER, lightcolor=RAISED,
                darkcolor=RAISED, padding=(10, 5), focusthickness=1, focuscolor=RAISED)
    s.map("TButton",
          background=[("disabled", SURFACE), ("pressed", BORDER), ("active", HOVER)],
          lightcolor=[("disabled", SURFACE), ("active", HOVER)],
          darkcolor=[("disabled", SURFACE), ("active", HOVER)],
          bordercolor=[("focus", ACCENT)],
          foreground=[("disabled", SUBTLE)])
    s.configure("Accent.TButton", background=ACCENT, foreground="white", bordercolor=ACCENT, lightcolor=ACCENT,
                darkcolor=ACCENT, font=FONT_BOLD, padding=(10, 7), focuscolor=ACCENT)
    s.map("Accent.TButton",
          background=[("disabled", SURFACE), ("pressed", ACCENT_DOWN), ("active", ACCENT_HOVER)],
          lightcolor=[("disabled", SURFACE), ("pressed", ACCENT_DOWN), ("active", ACCENT_HOVER)],
          darkcolor=[("disabled", SURFACE), ("pressed", ACCENT_DOWN), ("active", ACCENT_HOVER)],
          bordercolor=[("disabled", BORDER), ("focus", "white")],
          foreground=[("disabled", SUBTLE)])

    _indicators(root, s)
    for w in ("TCheckbutton", "TRadiobutton"):
        s.configure(w, background=BG, foreground=FG, indicatorbackground=FIELD, indicatorforeground="white",
                    indicatormargin=(0, 0, 6, 0), focuscolor=BG, upperbordercolor=BORDER,
                    lowerbordercolor=BORDER)
        s.map(w, background=[("active", BG)],
              indicatorbackground=[("selected", ACCENT), ("pressed", HOVER), ("active", HOVER)],
              foreground=[("disabled", SUBTLE)])

    for w in ("TEntry", "TCombobox", "TSpinbox"):
        s.configure(w, fieldbackground=FIELD, foreground=FG, background=RAISED, bordercolor=BORDER,
                    lightcolor=FIELD, darkcolor=FIELD, arrowcolor=MUTED, insertcolor=FG, padding=(5, 3),
                    selectbackground=ACCENT, selectforeground="white")
        s.map(w, bordercolor=[("focus", ACCENT)], lightcolor=[("focus", FIELD)],
              fieldbackground=[("readonly", FIELD), ("disabled", SURFACE)],
              foreground=[("readonly", FG), ("disabled", SUBTLE)],
              background=[("active", HOVER), ("pressed", HOVER)],
              arrowcolor=[("active", FG)],
              selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)])

    s.configure("TNotebook", background=BG, bordercolor=BORDER, tabmargins=(0, 0, 0, 0), lightcolor=BG,
                darkcolor=BG)
    s.configure("TNotebook.Tab", background=BG, foreground=MUTED, bordercolor=BG, lightcolor=BG,
                darkcolor=BG, padding=(16, 6), font=FONT_BOLD)
    s.map("TNotebook.Tab", background=[("selected", SURFACE), ("active", HOVER)],
          foreground=[("selected", FG), ("active", FG)],
          lightcolor=[("selected", ACCENT)], bordercolor=[("selected", BORDER)])

    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD, bordercolor=BORDER,
                lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
    for o in ("Vertical", "Horizontal"):
        s.configure(f"{o}.TScrollbar", background=RAISED, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED,
                    lightcolor=RAISED, darkcolor=RAISED, gripcount=0)
        s.map(f"{o}.TScrollbar", background=[("active", HOVER)])
    s.configure("TSeparator", background=BORDER)
    return s


def _indicators(root, s):
    """Rounded check boxes with a tick, and round radio buttons (clam's own draw an X)."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:
        return
    n, k = 16, 4                                  # size in pixels, drawn 4x and scaled down

    def make(kind, on, hover=False):
        im = Image.new("RGBA", (n * k, n * k), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        box = (k, k, n * k - k - 1, n * k - k - 1)
        fill = ACCENT if on else (HOVER if hover else FIELD)
        line = ACCENT if on else ("#56627a" if hover else "#4a5468")
        if kind == "check":
            d.rounded_rectangle(box, radius=3 * k, fill=fill, outline=line, width=k)
            if on:
                d.line([(4.2 * k, 8.3 * k), (6.8 * k, 10.8 * k), (11.8 * k, 5.4 * k)], fill="white",
                       width=int(1.9 * k), joint="curve")
        else:
            d.ellipse(box, fill=FIELD if not hover else HOVER, outline=ACCENT if on else line, width=k)
            if on:
                d.ellipse((5 * k, 5 * k, n * k - 5 * k - 1, n * k - 5 * k - 1), fill=ACCENT)
        out = Image.new("RGBA", (n + 7, n), (0, 0, 0, 0))     # 7 px gap before the text
        out.paste(im.resize((n, n), Image.LANCZOS), (0, 0))
        return ImageTk.PhotoImage(out, master=root)

    imgs = {f"{kind}{st}": make(kind, *st_args) for kind in ("check", "radio")
            for st, st_args in (("off", (False,)), ("on", (True,)), ("hover", (False, True)))}
    root._theme_imgs = imgs                       # keep references
    for kind, w in (("check", "Checkbutton"), ("radio", "Radiobutton")):
        s.element_create(f"Dark.{w}.indicator", "image", imgs[f"{kind}off"],
                         ("selected", imgs[f"{kind}on"]), ("active", imgs[f"{kind}hover"]),
                         border=0, sticky="w")
        s.layout(f"T{w}", [(f"{w}.padding", {"sticky": "nswe", "children": [
            (f"Dark.{w}.indicator", {"side": "left", "sticky": ""}),
            (f"{w}.focus", {"side": "left", "sticky": "w", "children": [
                (f"{w}.label", {"sticky": "nswe"})]})]})])
        s.configure(f"T{w}", padding=(2, 2))


def dark_titlebar(win: tk.Misc):
    """Ask Windows 10/11 for a dark title bar on this window (ignored elsewhere)."""
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):          # DWMWA_USE_IMMERSIVE_DARK_MODE (newer / older builds)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
    except Exception:
        pass


def style_text(w: tk.Text):
    w.configure(background=FIELD, foreground=FG, insertbackground=FG, selectbackground=ACCENT,
                selectforeground="white", relief="flat", borderwidth=0, highlightthickness=0, padx=8, pady=6)
