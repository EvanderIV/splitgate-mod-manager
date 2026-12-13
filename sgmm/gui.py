"""Splitgate Mod Manager window (tkinter + Pillow). All real work is done by sgmm.cli's do_* functions.

Look: deep navy UI, Splitgate blue/orange accents, anti-aliased rounded widgets rendered with Pillow (3x supersampled),
art baked into sgmm/assets by tools/make_assets.py. Everything scales with the display DPI.
"""
import ctypes
import json
import math
import os
import queue
import threading
import time
import tkinter as tk
import traceback
import zipfile
import zlib
from tkinter import font as tkfont
from tkinter import messagebox

from PIL import Image, ImageDraw, ImageTk

from . import (__version__, browse, catalog, cli, compose, exepatch, history, launcher, look, osdep, paks, paths,
               scrolling, state)

# ---------------------------------------------------------------- palette
BG, PANEL, PANEL_HI, BORDER = "#0B1020", "#121A30", "#17213E", "#243158"
TEXT, MUTED, DIM = "#E8EEFF", "#8FA0C8", "#5B6B94"
BLUE, BLUE_HI = "#2F7BFF", "#5A98FF"
ORANGE, GREEN, RED = "#FF6A2C", "#2ED47A", "#FF4D5E"
YELLOW, YELLOW_BG = "#FFC83D", "#2B2410"
TRACK = "#2A3558"                                      # a switch that is off
CARD_H = 76                                             # a closed mod card, logical pixels


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def asset(name):
    return compose.resource("assets", name)


def bind_wheel(widget, handler, everywhere=False):
    """Mouse-wheel scrolling on every system. Windows (and macOS) send <MouseWheel> with a delta; Tk on X11 (Linux)
    sends <Button-4> (up) and <Button-5> (down) instead, given here as delta +120 / -120 so handlers stay the same."""
    bind = widget.bind_all if everywhere else widget.bind

    def x11(delta):
        def call(event):
            event.delta = delta
            return handler(event)
        return call
    bind("<MouseWheel>", handler)
    bind("<Button-4>", x11(120))
    bind("<Button-5>", x11(-120))


def _dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


class Art:
    """Builds and caches anti-aliased rounded-rect images at the current UI scale."""

    def __init__(self, scale):
        self.s = scale
        self.cache = {}

    def px(self, v):
        return max(1, int(round(v * self.s)))

    def box(self, w, h, r, fill, outline=None, ow=1):
        key = ("box", w, h, r, fill, outline, ow)
        if key not in self.cache:
            W, H, R, k = self.px(w), self.px(h), self.px(r), 3
            im = Image.new("RGBA", (W * k, H * k), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rounded_rectangle((0, 0, W * k - 1, H * k - 1), R * k, fill=rgb(fill) + (255,))
            if outline:
                d.rounded_rectangle((0, 0, W * k - 1, H * k - 1), R * k, outline=rgb(outline) + (255,), width=self.px(ow) * k)
            self.cache[key] = ImageTk.PhotoImage(im.resize((W, H), Image.LANCZOS))
        return self.cache[key]

    def switch(self, on, enabled=True):
        key = ("sw", on, enabled)
        if key not in self.cache:
            W, H, k = self.px(46), self.px(24), 4
            im = Image.new("RGBA", (W * k, H * k), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            track = rgb(BLUE) if on else rgb(TRACK)
            if not enabled:
                track = rgb("#1B2440")
            d.rounded_rectangle((0, 0, W * k - 1, H * k - 1), H * k // 2, fill=track + (255,))
            pad = 3 * k * self.s
            kn = H * k - 2 * pad
            x = W * k - pad - kn if on else pad
            d.ellipse((x, pad, x + kn, pad + kn), fill=(255, 255, 255, 255 if enabled else 110))
            self.cache[key] = ImageTk.PhotoImage(im.resize((W, H), Image.LANCZOS))
        return self.cache[key]

    def photo(self, path, w=None, h=None, radius=0):
        key = ("photo", path, w, h, radius)
        if key not in self.cache:
            im = Image.open(path).convert("RGBA")
            if w and h:
                W, H = self.px(w), self.px(h)
                s = max(W / im.width, H / im.height)
                im = im.resize((max(W, round(im.width * s)), max(H, round(im.height * s))), Image.LANCZOS)
                x, y = (im.width - W) // 2, (im.height - H) // 2
                im = im.crop((x, y, x + W, y + H))
            elif w:
                im = im.resize((self.px(w), round(im.height * self.px(w) / im.width)), Image.LANCZOS)
            if radius:
                k = 3
                m = Image.new("L", (im.width * k, im.height * k), 0)
                ImageDraw.Draw(m).rounded_rectangle((0, 0, m.width - 1, m.height - 1), self.px(radius) * k, fill=255)
                im.putalpha(m.resize(im.size, Image.LANCZOS))
            self.cache[key] = ImageTk.PhotoImage(im)
        return self.cache[key]


def button_styles():
    """kind -> (fill, fill under the pointer, text, outline), in the current palette."""
    return {"primary": (BLUE, BLUE_HI, "#FFFFFF", None), "secondary": (PANEL_HI, "#1F2B50", TEXT, BORDER),
            "ghost": (BG, PANEL_HI, MUTED, None), "danger": (BG, "#2A1520", RED, None),
            "warn": (ORANGE, "#FF8550", "#1A0A02", None),
            "update": (YELLOW, "#FFD76B", "#221A02", None), "dismiss": (YELLOW_BG, "#41361A", YELLOW, None)}


class Btn(tk.Canvas):
    """Flat rounded button. kind: primary | secondary | ghost | danger."""
    STYLES = button_styles()

    def __init__(self, master, art, text, command, kind="secondary", w=140, h=36, font=None, bg=None, icon=None):
        if font is not None:                          # a wider font (or longer words) widens the button
            needed = font.measure(text) + (icon.width() + art.px(6) if icon else 0)
            if needed > art.px(w) - art.px(8):
                w = int(math.ceil(needed / art.s)) + 14
        self.art, self.cmd, self.kind, self.w, self.h = art, command, kind, w, h
        super().__init__(master, width=art.px(w), height=art.px(h), bg=bg or BG, highlightthickness=0, bd=0,
                         cursor="hand2")
        fill, hover, fg, line = self.STYLES[kind]
        self.fill, self.hover, self.fg, self.line = fill, hover, fg, line
        self.img = self.create_image(0, 0, anchor="nw", image=art.box(w, h, 9, fill, line))
        self.txt = self.create_text(art.px(w) // 2, art.px(h) // 2, text=text, fill=fg, font=font)
        if icon:                                      # a picture before the words, the pair centred together
            self.icon = icon                          # Tk needs the reference kept
            left, _, right, _ = self.bbox(self.txt)
            wide, gap = right - left, art.px(6)
            start = (art.px(w) - icon.width() - gap - wide) // 2
            self.create_image(start, art.px(h) // 2, anchor="w", image=icon)
            self.coords(self.txt, start + icon.width() + gap + wide // 2, art.px(h) // 2)
        self.bind("<Enter>", lambda e: self._paint(self.hover))
        self.bind("<Leave>", lambda e: self._paint(self.fill))
        self.bind("<ButtonRelease-1>", lambda e: self.cmd() if self.cget("cursor") == "hand2" else None)

    def _paint(self, color):
        if self.cget("cursor") == "hand2":
            self.itemconfigure(self.img, image=self.art.box(self.w, self.h, 9, color, self.line))

    def set_text(self, t):
        self.itemconfigure(self.txt, text=t)


class RefreshButton(tk.Canvas):
    """A bare circular-arrow icon (no button frame) that reloads the catalog; its name appears on hover."""
    SIZE = 32

    def __init__(self, master, app, command, tip="Refresh catalog"):
        side = app.art.px(self.SIZE)
        super().__init__(master, width=side, height=side, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
        self.app, self.command, self.tip_text, self.tip = app, command, tip, None
        self.pictures = [ImageTk.PhotoImage(self._draw(side, color), master=self) for color in (MUTED, TEXT)]
        self.image = self.create_image(0, 0, anchor="nw", image=self.pictures[0])
        self.bind("<Enter>", lambda e: self._hover(True))
        self.bind("<Leave>", lambda e: self._hover(False))
        self.bind("<ButtonRelease-1>", lambda e: self.command())

    @staticmethod
    def _draw(side, color):
        k = 4                                                # supersampled, so the curve is smooth
        big = side * k
        im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        c, r, line = big / 2, big * 0.26, int(big * 0.075)
        fill = rgb(color) + (255,)
        d.arc((c - r, c - r, c + r, c + r), 20, 320, fill=fill, width=line)
        # the arrow head sits on the end of the arc (320 degrees), pointing onwards, clockwise
        angle = math.radians(320)
        mid = r - line / 2
        x, y = c + mid * math.cos(angle), c + mid * math.sin(angle)
        along, out = (-math.sin(angle), math.cos(angle)), (math.cos(angle), math.sin(angle))
        size = big * 0.13
        d.polygon([(x + along[0] * size, y + along[1] * size), (x + out[0] * size, y + out[1] * size),
                   (x - out[0] * size, y - out[1] * size)], fill=fill)
        return im.resize((side, side), Image.LANCZOS)

    def _hover(self, on):
        self.itemconfigure(self.image, image=self.pictures[int(on)])
        if self.tip:
            self.tip.destroy()
            self.tip = None
        if on:
            self.tip = tk.Label(self.app, text=self.tip_text, bg=PANEL_HI, fg=TEXT, font=self.app.f_small, padx=8,
                                pady=3, highlightthickness=1, highlightbackground=BORDER)
            self.tip.place(x=self.winfo_rootx() - self.app.winfo_rootx() + self.winfo_width() // 2, anchor="n",
                           y=self.winfo_rooty() - self.app.winfo_rooty() + self.winfo_height() + 4)
            self.tip.lift()


class App(tk.Tk):
    def __init__(self):
        _dpi_aware()
        super().__init__(className=osdep.WINDOW_CLASS)    # Linux: matches the menu entry's StartupWMClass
        self.scale = max(1.0, self.winfo_fpixels("1i") / 96.0)
        self.art = Art(self.scale)
        self.title("Splitgate Mod Manager")
        self.look = look.load()                            # the appearance choices; colours come first
        look.apply(self.look)
        self.configure(bg=BG)
        self.geometry("%dx%d" % (self.art.px(1020), self.art.px(760)))
        self.minsize(self.art.px(900), self.art.px(620))
        self.make_fonts()
        try:
            self.iconphoto(True, tk.PhotoImage(file=asset("app_96.png")))
        except tk.TclError:
            pass
        self.q = queue.Queue()
        self.file_log = cli.Log(to_console=False)          # everything shown in the window also goes to sgmm.log
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.remote, self.icons, self.busy, self.dirty, self.show_log = {}, {}, False, False, False
        self.applied_ok = False
        self.tip, self.modal = None, None
        self.selected, self.wide, self.cards = None, False, {}   # picked mod; side panel showing; mid -> card
        self.updates_dismissed = False                      # per run: the bar returns on the next launch
        self.catalog_state = "loading"                      # loading | ok | failed
        self.auto = bool(paths.load_config().get("auto_apply", True))
        self.status_text = "Ready."
        self.anim = 0
        from . import icons                                 # imported here: it builds on this module
        self.icon_buttons = icons.IconButtons(self)
        self._build()
        from . import titlebar                              # imported here: it builds on this module
        self.title_bar = titlebar.install(self)             # None = the standard Windows bar stays
        self.title_height = titlebar.HEIGHT if self.title_bar else 0
        if self.title_bar:
            self.title_bar.grid(row=0, column=0, sticky="ew")
            self.geometry("%dx%d" % (self.art.px(1020), self.art.px(760 + self.title_height)))
            self.minsize(self.art.px(900), self.art.px(620 + self.title_height))
        launcher.refresh()                                  # tell the Steam launcher where this program is now
        s = state.load()
        if history.sync(s):                                 # a linked mod was rebuilt since last time
            state.save(s)
        self.after(100, self._pump)
        self.after(60, self._animate)
        self.refresh()
        self.refresh_catalog(quiet=True)
        from . import setup_screen                          # imported here: it builds on this module
        self.setup = setup_screen.SetupScreen(self, self.setup_done) if setup_screen.needed() else None

    # name -> (heading font?, size): hero, lead and fact are the side panel's
    FONTS = {"title": (True, 14), "head": (True, 11), "body": (False, 10), "small": (False, 9), "btn": (True, 10),
             "tiny": (False, 8), "hero": (True, 28), "lead": (False, 15), "fact": (False, 12), "key": (True, 10)}

    def make_fonts(self):
        """Create self.f_*, or change them in place when the font choice changes."""
        fams = set(tkfont.families())
        head = "Bahnschrift SemiBold" if "Bahnschrift SemiBold" in fams else "Segoe UI Semibold"
        body = "Segoe UI"
        mono = look.mono_family(fams) if self.look["mono_font"] else None
        for name, (heading, size) in self.FONTS.items():
            if mono:                       # fixed-width letters are wider, so a size down; headings in bold
                settings = {"family": mono, "size": size - (3 if size > 20 else 1),
                            "weight": "bold" if heading else "normal"}
            else:
                settings = {"family": head if heading else body, "size": size, "weight": "normal"}
            font = getattr(self, "f_" + name, None)
            if font:
                font.configure(**settings)
            else:
                setattr(self, "f_" + name, tkfont.Font(**settings))

    def restyle(self, reopen=False):
        """Apply changed appearance choices to the open window: everything below the title bar is built again."""
        written = self.log_box.get("1.0", "end-1c")
        chosen = self.filters.snapshot()
        top = self.list.canvasy(0)
        self.hide_tip()
        self.filters.close_menu()
        for sequence in ("<Button-1>", "<Escape>"):       # the old filter bar's window-wide bindings
            self.unbind_all(sequence)
        if self.banner.job:
            self.head.after_cancel(self.banner.job)
        for child in self.winfo_children():
            if child is not self.title_bar:
                child.destroy()
        look.apply(self.look)
        self.make_fonts()
        self.art.cache.clear()
        self.icon_buttons.cache.clear()
        self.configure(bg=BG)
        self._build()
        self.filters.restore(chosen)
        self._pack_tools(self.filters.tab)
        if written:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", written + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        if self.show_log:
            self.show_log = False
            self.toggle_log()
        if self.title_bar:
            from . import titlebar
            self.title_bar.restyle()
            titlebar.darken_frame(self)
        self.refresh()
        self.update_idletasks()
        self.arrange(self.body.winfo_width())
        self.update_idletasks()
        self.list.yview_moveto(top / max(1, self.inner.winfo_reqheight()))
        if reopen:                                    # after the new layout has settled
            self.after(80, self.look_menu.open)

    def setup_done(self):
        self.setup = None
        self.refresh()

    def call_soon(self, fn):
        """Thread-safe: run fn on the window's own thread."""
        self.q.put(("call", fn))

    def S(self, v):
        return self.art.px(v)

    # ------------------------------------------------------------ layout
    def _build(self):
        S = self.S
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)
        # header: banner + wordmark + status chips
        self.head = tk.Canvas(self, height=S(190), bg=BG, highlightthickness=0, bd=0)
        self.head.grid(row=1, column=0, sticky="ew")
        from . import banner                                # imported here: it builds on this module
        self.banner = banner.Banner(self.head, self.art, 190)
        for y, text, color, font in ((108, "M O D   M A N A G E R", BLUE_HI, self.f_head),
                                     (128, "v%s" % __version__, MUTED, self.f_tiny)):
            for dx, fill in ((1, "#02040A"), (0, color)):   # a dark copy underneath as the text's shadow
                item = self.head.create_text(S(40 + dx), S(y + dx), anchor="w", text=text, fill=fill, font=font)
        # the notices (credits and licences) sit behind a small "i" after the version, the last text drawn above
        self.info_button = self.icon_buttons.add(self.head, self.head.bbox(item)[2] + S(28), S(128), "info",
                                                 "Licences", self.on_licenses)
        from . import look_menu                             # imported here: it builds on this module
        self.look_menu = look_menu.LookMenu(self, self.head)
        self.chip_y = S(160)
        # notice bar (patch needed / legacy pak)
        self.notice = tk.Frame(self, bg=BG)
        self.notice.grid(row=2, column=0, sticky="ew", padx=S(26))
        # body: the toolbar and mod list on the left; on wide windows, a details panel fills the rest
        body = self.body = tk.Frame(self, bg=BG)
        body.grid(row=3, column=0, rowspan=2, sticky="nsew", padx=S(26))
        left = self.left = tk.Frame(body, bg=BG)           # both halves are placed by arrange()
        left.place(x=0, y=0, relwidth=1, relheight=1)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        from . import details, filter_bar, tabs             # imported here: they build on this module
        self.tabs = tabs.TabBar(left, self)
        self.tabs.grid(row=0, column=0, sticky="ew", pady=(S(10), 0))
        bar = self.toolbar = tk.Frame(left, bg=BG)
        bar.grid(row=1, column=0, sticky="w", pady=(S(8), S(6)))
        self.filters = filter_bar.FilterBar(bar, self)
        self.filters.pack(side="left", padx=(0, S(10)))
        # each tab carries only its own buttons
        self.refresh_button = RefreshButton(bar, self, lambda: self.refresh_catalog())
        self.file_button = Btn(bar, self.art, "Install from file\u2026", self.on_install_file, "ghost", 124, 32,
                               self.f_btn)
        self.catalog_button = Btn(bar, self.art, "Add catalog\u2026", self.on_add_catalog, "ghost", 108, 32, self.f_btn)
        self.tool_sets = {"installed": [self.file_button], "store": [self.refresh_button, self.catalog_button]}
        self.tool_buttons = []
        self._pack_tools("installed")
        self.panel = details.ModPanel(body, self)
        body.bind("<Configure>", lambda e: self.arrange(e.width))
        # scrollable card list
        wrap = tk.Frame(left, bg=BG)
        wrap.grid(row=2, column=0, sticky="nsew")
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.list = tk.Canvas(wrap, bg=BG, highlightthickness=0, bd=0)
        self.list.grid(row=0, column=0, sticky="nsew")
        self.inner = tk.Frame(self.list, bg=BG)
        self.win = self.list.create_window(0, 0, anchor="nw", window=self.inner)
        self.list.bind("<Configure>", self._on_list_resize)
        self.inner.bind("<Configure>", lambda e: self.fit_scroll())
        self.scroller = scrolling.Scroller(
            self.list, lambda: self.look["smooth_scroll"],
            lambda notches: self.list.yview_scroll(int(notches) * 2, "units"),
            lambda: self.list.winfo_height() * 0.2)
        bind_wheel(self, lambda e: self.scroller.wheel(e.delta), everywhere=True)
        # footer
        foot = tk.Frame(self, bg=BG)
        foot.grid(row=5, column=0, sticky="ew", padx=S(26), pady=(S(8), S(6)))
        foot.columnconfigure(0, weight=1)
        self.progress = tk.Canvas(foot, height=S(6), bg=BG, highlightthickness=0, bd=0)
        self.progress.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, S(6)))
        self.status = tk.Label(foot, text=self.status_text, bg=BG, fg=MUTED, font=self.f_small, anchor="w",
                               justify="left", wraplength=self.S(820))
        self.status.grid(row=1, column=0, sticky="ew")
        logs = tk.Frame(foot, bg=BG)
        logs.grid(row=1, column=1, sticky="e")

        def wrap_status(_e=None):                          # the message wraps in whatever the right-hand side leaves
            if not self.status.winfo_exists():             # a resize reported while the footer is being taken down
                return
            self.status.config(wraplength=max(self.S(300), foot.winfo_width() - logs.winfo_reqwidth() - self.S(12)))
        foot.bind("<Configure>", wrap_status)
        logs.bind("<Configure>", wrap_status)
        # here and not among the big buttons: those fill their row, and a squeezed label loses both its ends
        self.dirty_lbl = tk.Label(logs, text="", bg=BG, fg=ORANGE, font=self.f_small)
        self.dirty_lbl.pack(side="left", padx=(0, S(10)))
        self.history_button = Btn(logs, self.art, "Version history", self.on_history, "ghost", 118, 28, self.f_small)
        self.history_button.pack(side="left")
        Btn(logs, self.art, "Activity log", self.toggle_log, "ghost", 110, 28, self.f_small).pack(side="left")
        btns = tk.Frame(foot, bg=BG)
        btns.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(S(8), 0))
        self.apply_btn = Btn(btns, self.art, "Apply to game", lambda: self.run(cli.do_apply, clears_dirty=True), "primary", 170, 42, self.f_head)
        self.apply_btn.pack(side="left")
        Btn(btns, self.art, "Steam launch option", self.on_launch_option, "secondary", 170, 42, self.f_btn).pack(side="left", padx=S(8))
        self.data_button = Btn(btns, self.art, "Data", lambda: osdep.open_external(paths.home()), "ghost", 82, 42,
                               self.f_btn, icon=self.icon_buttons.glyph("folder", 20))
        self.data_button.pack(side="left")
        self.tip_above(self.data_button, "Open data folder")
        Btn(btns, self.art, "Remove all mods", self.on_uninstall_all, "danger", 140, 42, self.f_btn).pack(side="right")
        auto = tk.Frame(btns, bg=BG)
        auto.pack(side="right", padx=self.S(18))
        tk.Label(auto, text="Auto-Apply", image=self.icon_buttons.glyph("bolt", 17), compound="left", bg=BG, fg=MUTED,
                 font=self.f_small, padx=self.S(2)).pack(side="left", padx=(0, self.S(8)))
        self.auto_sw = tk.Label(auto, bg=BG, bd=0, cursor="hand2", image=self.art.switch(self.auto))
        self.auto_sw.pack(side="left")
        self.auto_sw.bind("<Button-1>", lambda e: self.toggle_auto())
        self.gamemode_sw = None
        gm = self.gamemode_offer()
        if gm["offered"]:                                   # Linux, with gamemoderun available or already in use
            self.gamemode = gm["on"]
            box = tk.Frame(btns, bg=BG)
            box.pack(side="right", padx=(self.S(18), 0))
            tk.Label(box, text="GameMode", bg=BG, fg=MUTED, font=self.f_small).pack(side="left", padx=(0, self.S(8)))
            self.gamemode_sw = tk.Label(box, bg=BG, bd=0, cursor="hand2", image=self.art.switch(self.gamemode))
            self.gamemode_sw.pack(side="left")
            self.gamemode_sw.bind("<Button-1>", lambda e: self.toggle_gamemode())
        self.log_box = tk.Text(self, height=8, bg=PANEL, fg=MUTED, bd=0, highlightthickness=0, font=("Consolas", 9),
                               state="disabled", wrap="word", insertbackground=TEXT)

    def _on_list_resize(self, e):
        self.list.itemconfigure(self.win, width=e.width)
        self.fit_scroll()
        self.after_idle(self.draw_cards)

    def fit_scroll(self):
        """The list scrolls over its cards, and never over less than its own height: Tk would otherwise let a short
        list be dragged down from the top, leaving a gap above it."""
        height = max(self.inner.winfo_reqheight(), self.list.winfo_height())
        self.list.configure(scrollregion=(0, 0, self.list.winfo_width(), height))

    # ------------------------------------------------------------ plumbing
    def log(self, msg):
        self.file_log(msg)
        self.q.put(("log", msg))

    def on_close(self):
        if self.busy:                                      # closing now would kill the worker mid-write
            self.log("Still working - the window can be closed as soon as this finishes.")
            return
        self.destroy()

    def destroy(self):
        self._dead = True
        super().destroy()

    def _pump(self):
        if getattr(self, "_dead", False):
            return
        try:
            while True:
                kind, val = self.q.get_nowait()
                if kind == "log":
                    self.log_box.configure(state="normal")
                    self.log_box.insert("end", val + "\n")
                    self.log_box.see("end")
                    self.log_box.configure(state="disabled")
                    self.status_text = val.strip()[:400]
                    self.status.config(text=self.status_text,
                                       fg=RED if val.startswith("error") else GREEN if val.startswith("Applied") else MUTED)
                elif kind == "done":
                    self.busy = False
                    self.refresh()
                elif kind == "call":
                    val()
                elif kind == "catalog":
                    self.remote, self.catalog_state = val, "ok"
                    self.refresh()
                elif kind == "catalog_failed":
                    self.catalog_state = "failed"
                    self.refresh()
        except queue.Empty:
            pass
        self.after(100, self._pump)

    def _animate(self):
        if getattr(self, "_dead", False):
            return
        w = self.progress.winfo_width()
        self.progress.delete("all")
        if self.busy and w > 10:
            self.anim = (self.anim + 18) % (w + 220)
            x1 = self.anim - 220
            self.progress.create_rectangle(0, 0, w, self.S(6), fill=PANEL, width=0)
            self.progress.create_rectangle(max(0, x1), 0, min(w, x1 + 220), self.S(6), fill=BLUE, width=0)
        else:
            self.progress.create_rectangle(0, 0, w, self.S(6), fill=BG, width=0)
        self.after(30, self._animate)

    def run(self, fn, *a, mark_dirty=False, clears_dirty=False):
        if self.busy:
            return False
        self.busy = True

        warnings = []

        def attempt(f, *args):
            try:
                result = f(self.log, *args)
                if str(result).startswith("error:"):        # partial success: repeat it after the apply messages
                    warnings.append(result)
                return True
            except SystemExit as e:
                self.log("error: %s" % e)
            except Exception as e:
                self.log("error: %s" % e)
                self.file_log(traceback.format_exc())
            return False

        def work():
            ok = attempt(fn, *a)
            if ok and mark_dirty:
                self.dirty, self.applied_ok = True, False
                if self.auto:
                    self.log("Applying changes to the game\u2026")
                    if attempt(cli.do_apply):
                        self.dirty, self.applied_ok = False, True
            elif ok and clears_dirty:
                self.dirty, self.applied_ok = False, True
            for w in warnings:
                self.log(w)
            self.q.put(("done", None))
        threading.Thread(target=work, daemon=True).start()
        return True

    def toggle_auto(self):
        self.auto = not self.auto
        cfg = paths.load_config()
        cfg["auto_apply"] = self.auto
        paths.save_config(cfg)
        self.auto_sw.config(image=self.art.switch(self.auto))
        self.log("Automatic apply is now %s" % ("ON" if self.auto else "OFF"))
        if self.auto and self.dirty:
            self.run(cli.do_apply, clears_dirty=True)

    def on_licenses(self):
        """The "i" by the version number: read the notices, or save the source code that comes with the program."""
        from . import dialogs
        if self.modal:
            return
        self.hide_tip()
        self.filters.close_menu()
        self.modal = dialogs.LicencesDialog(self, self.open_notices, self.save_source)

    def save_source(self):
        from tkinter import filedialog
        dest = filedialog.asksaveasfilename(title="Save source code", initialfile=cli.SOURCE,
                                            defaultextension=".zip", filetypes=[("Zip archive", "*.zip")])
        if not dest:
            return
        try:
            saved = cli.save_source(dest)
        except OSError as e:
            self.log("error: could not save the source code (%s)" % e)
            return
        self.log("Source code saved: %s" % saved if saved else
                 "This copy of the manager carries no source archive (a build adds it: python build.py).")

    def open_notices(self):
        """Open the third-party notices (credits and licences) in the system's text viewer."""
        path = cli.licenses_file()
        if not path:
            self.log("This copy of the manager has no notices file (a build writes it: python build.py).")
            return
        try:
            osdep.open_external(path)
            self.log("Third-party notices: %s" % path)
        except OSError as e:
            self.log("error: could not open %s (%s)" % (path, e))

    @staticmethod
    def gamemode_offer():
        """{"offered", "on"} for the GameMode switch; never offered on Windows, nor if Steam can't be read."""
        if osdep.WINDOWS:
            return {"offered": False, "on": False}
        try:
            return cli.launch_plan()["gamemode"]
        except Exception:
            return {"offered": False, "on": False}

    def toggle_gamemode(self):
        """GameMode on/off. Steam keeps its own copy of the launch option, so the new line is copied for pasting."""
        self.gamemode = not self.gamemode
        if self.gamemode_sw is not None:
            self.gamemode_sw.config(image=self.art.switch(self.gamemode))
        line = cli.set_gamemode(self.gamemode, self.log)
        self.clipboard_clear()
        self.clipboard_append(line)
        self.log("Copied. Paste it into Steam to make the change count.")
        return line

    def toggle_log(self):
        self.show_log = not self.show_log
        if self.show_log:
            self.log_box.grid(row=6, column=0, sticky="ew", padx=self.S(26), pady=(0, self.S(10)))
        else:
            self.log_box.grid_forget()

    # ------------------------------------------------------------ header chips + notices
    def chip(self, x, text, color):
        S = self.S
        w = 26 + self.f_small.measure(text) / self.scale + 16     # dot + gap on the left, matching air on the right
        self.head.create_image(x, self.chip_y, anchor="w", image=self.art.box(w, 26, 13, "#0E1730", color, 1))
        self.head.create_oval(x + S(11), self.chip_y - S(4), x + S(19), self.chip_y + S(4), fill=color, width=0)
        self.head.create_text(x + S(26), self.chip_y, anchor="w", text=text, fill=TEXT, font=self.f_small)
        return x + S(w) + S(8)

    def _script_and_launch_notes(self, game, s):
        """Things that make mods silently not work: script mods without UE4SS in the game, and (Flatpak/Snap Steam,
        no launcher) a Steam launch option that lacks the game switches the mods need."""
        from . import launch_option
        notes = []
        try:
            lua = sorted({mid for mid, _d, op in compose.active_ops(s)[0] if op["op"] == "lua"})
        except Exception:
            lua = []
        from . import ue4ss
        st = ue4ss.status(game, s)
        if lua and (st == "blocked" or (st == "absent" and not ue4ss.available())):
            names = ", ".join(s["installed"][m].get("name", m) if m in s["installed"] else m for m in lua)
            why = ("the game folder has another dwmapi.dll, which the manager won’t replace" if st == "blocked" else
                   "this build of the manager doesn’t include it")
            text = ("%s are script mods and need UE4SS, which can’t be installed (%s), so they won’t run."
                    if len(lua) > 1 else
                    "%s is a script mod and needs UE4SS, which can’t be installed (%s), so it won’t run.")
            notes.append((text % (names, why) + " Your other mods are not affected.", None, None))
        if not osdep.WINDOWS:
            try:
                plan = cli.launch_plan()
                stale = (plan["mode"] == "basic" and not plan["unknown"] and launch_option.normalized(
                    launch_option.current(game)[0]) != launch_option.normalized(plan["line"]))
            except Exception:
                stale = False
            if stale:
                notes.append(("Steam’s launch option for Splitgate needs updating for your mods: %s  (If you just "
                              "pasted it, this clears once Steam saves its settings.)" % plan["line"],
                              "Copy new line", lambda: self._copy_line(plan["line"])))
        return notes

    def _copy_line(self, line):
        self.clipboard_clear()
        self.clipboard_append(line)
        self.log("Copied: %s  Paste it into Splitgate → Properties → Launch Options, replacing what is there."
                 % line)
        try:
            osdep.open_external(cli.STEAM_PROPERTIES)
        except OSError:
            pass

    def refresh(self):
        S = self.S
        cfg, s = paths.load_config(), state.load()
        game = paths.find_game(cfg)
        self.head.delete("chip")
        before = set(self.head.find_all())
        x = S(40)
        notes = []
        if not game:
            x = self.chip(x, "Splitgate not found", RED)
            notes.append(("Splitgate wasn't found. Set game_dir in config.json (sgmm config).", None, None))
        else:
            st = exepatch.status(paths.exe_path(game))
            x = self.chip(x, "Game found", GREEN)
            if st["state"] == "patched":
                x = self.chip(x, "Mod support on", GREEN)
            elif st["state"] in ("original", "partial") and (st.get("known_build") or st["state"] == "partial"):
                x = self.chip(x, "Mod support off", ORANGE)
                notes.append(("Mods can't load until the game is patched to accept unsigned paks (reversible).",
                              "Enable mod support", lambda: self.run(cli.do_patch, mark_dirty=True)))
            else:
                x = self.chip(x, "Unknown game build", RED)
                notes.append(("This game version isn't recognised, so patching is disabled for safety.", None, None))
            if compose.legacy_present(game):
                notes.append(("The old standalone music pak is still installed and would double-apply.",
                              "Remove it", lambda: self.run(cli.do_adopt_legacy, mark_dirty=True)))
            notes += self._script_and_launch_notes(game, s)
        if launcher.status(cfg) in ("missing", "blocked"):
            notes.append((("The Steam launcher is gone or blocked, so Steam can\u2019t start Splitgate. Windows Security "
                           "may have quarantined it: allow it under Virus & threat protection \u2192 Protection history, "
                           "then reinstall.") if osdep.WINDOWS else
                          "The Steam launcher is gone, so Steam can\u2019t start Splitgate. Reinstall it.",
                          "Reinstall launcher", self.reinstall_launcher))
        o = paks.locate_oodle(cfg)
        x = self.chip(x, "Oodle ready" if o else "Oodle missing", GREEN if o else ORANGE)
        for it in set(self.head.find_all()) - before:
            self.head.addtag_withtag("chip", it)
        for w in self.notice.winfo_children():
            w.destroy()
        for text, label, cmd in notes:
            row = tk.Frame(self.notice, bg="#2A1A12", highlightbackground=ORANGE, highlightthickness=1)
            row.pack(fill="x", pady=(S(6), 0))
            tk.Label(row, text=text, bg="#2A1A12", fg="#FFD9C7", font=self.f_body, anchor="w",
                     justify="left", wraplength=S(640)).pack(side="left", padx=S(12), pady=S(8))
            if label:
                Btn(row, self.art, label, cmd, "warn", 170, 32, self.f_btn, bg="#2A1A12").pack(side="right", padx=S(8), pady=S(6))
        if self.dirty:
            self.dirty_lbl.config(text="\u25cf  Changes not applied yet", fg=ORANGE)
        elif self.applied_ok:
            self.dirty_lbl.config(text="\u2714  Applied to the game", fg=GREEN)
        else:
            self.dirty_lbl.config(text="")
        self.draw_cards()

    # ------------------------------------------------------------ mod cards
    ART_FOR = (("music", "t_helix"), ("sfx", "t_gun"), ("sound", "t_gun"), ("weapon", "t_gun"),
               ("announc", "t_hero"), ("voice", "t_hero"))
    ART_CYCLE = ("t_olympus", "t_sandtown", "t_portal")

    def art_for(self, mid, man=None):
        if man and man.get("art") and os.path.exists(asset(man["art"] + ".jpg")):
            return man["art"]
        for k, v in self.ART_FOR:
            if k in mid.lower():
                return v
        return self.ART_CYCLE[zlib.crc32(mid.encode()) % len(self.ART_CYCLE)]

    # ------------------------------------------------------------ tabs
    def _pack_tools(self, tab):
        for button in self.tool_buttons:
            button.pack_forget()
        self.tool_buttons = self.tool_sets[tab]
        for button in self.tool_buttons:
            button.pack(side="left", padx=(0, self.S(4)))

    def show_tab(self, tab):
        """Switch between the installed mods and the store."""
        if tab == self.filters.tab:
            return
        self.hide_tip()
        if self.refresh_button.tip:
            self.refresh_button._hover(False)
        self.selected = None
        self.filters.set_tab(tab)
        self._pack_tools(tab)
        self.arrange(self.body.winfo_width())
        self.view_changed()

    # ------------------------------------------------------------ layout that follows the window's width
    def arrange(self, available):
        """Narrow: the list uses the whole width. Wide: the list stops at a third of the screen (never narrower
        than the smallest window needs) and the details panel takes the rest."""
        S = self.S
        column = max(self.winfo_screenwidth() // 3, S(848))
        gap = S(18)
        wide = available - column - gap >= S(320)
        # placed, not gridded: their widths come from this rule alone, never from what is inside them
        if wide:
            self.left.place_configure(width=column, relwidth=0)
            self.panel.place(x=column + gap, y=S(10), width=available - column - gap, relheight=1, height=-S(10))
        else:
            self.panel.place_forget()
            self.left.place_configure(width=0, relwidth=1)
        # the search box gets what the rest of the toolbar leaves
        row = column if wide else available
        others = sum(w.winfo_reqwidth() + S(4) for w in self.tool_buttons) + S(10)
        self.filters.size_search(row - others)
        if wide != self.wide:
            self.wide = wide
            self.draw_cards()
            if wide:
                self.panel.show(self.selected)

    def select(self, mid):
        """A card was clicked: pick that mod, or unpick it if it already is."""
        before, self.selected = self.selected, None if mid == self.selected else mid
        s = state.load()
        for m in (before, self.selected):
            if m in self.cards:
                self.paint_card(s, m)
        if self.wide:
            self.panel.show(self.selected)
        elif self.selected:
            self.reveal(self.selected)

    def reveal(self, mid):
        """Scroll so that an expanded card is fully in view (or its top, if it is taller than the list)."""
        self.update_idletasks()
        card, total = self.cards.get(mid), self.inner.winfo_reqheight()
        if not card or total <= self.list.winfo_height():
            return
        self.fit_scroll()
        top, bottom = card.winfo_y(), card.winfo_y() + int(card.cget("height"))
        self.scroller.stop()
        shown = self.list.canvasy(0)
        if bottom > shown + self.list.winfo_height():
            self.list.yview_moveto(min(top, bottom - self.list.winfo_height()) / total)

    def view_changed(self):
        """The filter, search or sort changed: redraw from the top of the list."""
        self.draw_cards()
        self.scroller.stop()
        self.list.yview_moveto(0)

    def icon_path(self, s, mid, manifest=None):
        """The mod's own icon.png, else the catalog's icon, else baked Splitgate art."""
        inst = s["installed"].get(mid)
        icon = (catalog.installed_icon(inst) if inst else None) or self.icons.get(mid)
        return icon or asset(self.art_for(mid, manifest) + ".jpg")

    def draw_cards(self):
        S = self.S
        self.hide_tip()
        for w in self.inner.winfo_children():
            w.destroy()
        self.cards = {}
        s = state.load()
        if self.selected and self.selected not in s["installed"] and self.selected not in self.remote:
            self.selected = None
        if self.wide:
            self.panel.show(self.selected)
        by_priority = list(reversed(state.ranked(s)))                   # highest priority first
        f = self.filters
        ids = browse.listing(s, self.remote, f.tab, f.query, f.sort, f.reverse, **f.allowed())
        outdated = catalog.updates(s, self.remote)
        counts = {"installed": len(s["installed"])}
        if self.catalog_state == "ok" or self.remote:
            counts["store"] = len(self.remote)
        self.tabs.set(f.tab, counts, bool(outdated))
        try:
            _ops, over = compose.active_ops(s)
        except Exception:
            over = []
        overridden = {}                                                   # loser -> {winner: [slots]}
        for slot, loser, win in over:
            overridden.setdefault(loser, {}).setdefault(win, []).append(slot)
        width = self.card_width = max(self.list.winfo_width(), S(700))
        if f.tab == "installed" and outdated and not self.updates_dismissed:
            self.update_bar(width, outdated)
        if not ids:
            from . import tabs
            self.empty_button = tabs.empty_list(self, s)
            return
        if f.tab == "installed" and len(by_priority) > 1:
            tk.Label(self.inner, text="When two mods change the same thing, the higher priority wins (#1 is highest). "
                                      "The other still supplies everything else.",
                     bg=BG, fg=DIM, font=self.f_small, anchor="w").pack(fill="x", pady=(0, S(8)))
        self.card_context = (overridden, by_priority)
        for mid in ids:
            c = self.cards[mid] = tk.Canvas(self.inner, width=width, height=S(CARD_H), bg=BG, highlightthickness=0, bd=0)
            c.pack(fill="x", pady=(0, S(8)))
            c.bind("<Button-1>", lambda e, m=mid: self._card_clicked(e, m))
            self.paint_card(s, mid)

    def update_bar(self, width, ids):
        """A short yellow card above the mods: how many updates there are, Update all, and dismiss."""
        S, h = self.S, 48
        c = tk.Canvas(self.inner, width=width, height=S(h), bg=BG, highlightthickness=0, bd=0)
        c.pack(fill="x", pady=(0, S(10)))
        c.create_image(0, 0, anchor="nw", image=self.art.box(width / self.scale, h, 14, YELLOW_BG, YELLOW, 1))
        c.create_oval(S(18), S(20), S(26), S(28), fill=YELLOW, width=0)
        text = "1 mod update available" if len(ids) == 1 else "%d mod updates available" % len(ids)
        c.create_text(S(38), S(24), anchor="w", text=text, fill="#FFF0C2", font=self.f_head)
        close = Btn(c, self.art, "\u2715", self.dismiss_updates, "dismiss", 30, 30, self.f_btn, bg=YELLOW_BG)
        c.create_window(width - S(10), S(24), anchor="e", window=close)
        every = Btn(c, self.art, "Update all", lambda: self.update_all(ids), "update", 110, 30, self.f_btn, bg=YELLOW_BG)
        c.create_window(width - S(48), S(24), anchor="e", window=every)
        self.bar = c

    def update_all(self, ids):
        roots = {m: self.remote[m] for m in ids if m in self.remote}
        what = "%d updates" % len(ids)
        self._with_requirements(roots, list(ids), what, lambda: self.run(
            lambda lg: cli.do_update_all(ids, lg), mark_dirty=True))

    # ------------------------------------------------------------ installing, with whatever it depends on
    def install(self, mid):
        """The Install / Update button of a catalog mod."""
        if mid not in self.remote:
            return self.run(lambda lg: cli.do_install(mid, lg), mark_dirty=True)
        self._with_requirements({mid: self.remote[mid]}, [mid], self.remote[mid].get("name", mid),
                                lambda: self.run(lambda lg: cli.do_install(mid, lg), mark_dirty=True))

    def _with_requirements(self, roots, targets, what, alone, sizes=None, also_enable=(), then=None):
        """Run `alone` if the mods in `roots` need nothing new. Otherwise install what they need as well - after
        asking, whenever that means downloading something. `then(log)` runs after the requirements are in."""
        from . import deps
        if self.busy or self.modal:
            return
        s = state.load()
        needed = deps.plan(s, self.remote, roots)
        def install_everything(lg):
            warning = cli.do_install_all(needed.install, targets, lg, needed.enable + list(also_enable))
            if then:
                then(lg)
            return warning
        everything = lambda: self.run(install_everything, mark_dirty=True)
        if not needed.install and not needed.missing:
            return everything() if needed.enable else alone()
        from . import dialogs
        rows = [self._mod_row(s, dep, self.remote[dep].get("version", "?"), deps.install_size(self.remote[dep]))
                for dep in needed.install]
        own = sum(deps.install_size(e) for e in roots.values()) if sizes is None else sizes
        problems = [(self.remote.get(d, {}).get("name", d), why) for d, why in needed.missing]
        self.hide_tip()
        self.filters.close_menu()
        subject = what                                  # several mods at once ("3 updates"): just say so
        if len(roots) == 1:                             # one mod: show it as a card, counted in the total
            (mid, man), = roots.items()
            # an installed mod being switched on, or to a copy on disk, downloads nothing: show what it takes up
            own = (own or sum(f.get("size", 0) for f in man.get("files", []))
                   or deps.installed_size(s, mid, self.remote.get(mid)))
            subject = self._mod_row(s, mid, man.get("version", "?"), own)
            subject["name"] = man.get("name") or subject["name"]     # a mod from a file is in neither list yet
        self.modal = dialogs.ModListDialog(self, dialogs.INSTALL, subject, rows, own + sum(r["size"] for r in rows),
                                           everything, problems)

    def _mod_row(self, s, mid, version, size):
        """One line of a popup's mod list."""
        name = s["installed"].get(mid, {}).get("name") or self.remote.get(mid, {}).get("name", mid)
        return {"id": mid, "name": name, "version": version, "size": size, "icon": self.icon_path(s, mid)}

    def _install_file(self, path):
        try:
            with zipfile.ZipFile(path) as z:
                manifest = json.loads(z.read("mod.json").decode("utf-8"))
                unpacked = sum(i.file_size for i in z.infolist())
            mid = manifest["id"]
        except Exception:
            manifest = None                                  # let the installer explain what is wrong with it
        alone = lambda: self.run(lambda lg: cli.do_install(path, lg), mark_dirty=True)
        if manifest is None:
            return alone()
        self._with_requirements({mid: manifest}, [path], manifest.get("name", mid), alone, sizes=unpacked)

    def dismiss_updates(self):
        self.updates_dismissed = True
        self.draw_cards()

    def _category_chips(self, c, s, mid, x, limit):
        """Small labels on a card's bottom row: where the mod runs, then its tags. Returns the next free x.
        What doesn't fit before `limit` is counted in a final "+N"."""
        S = self.S
        side, tags = browse.categories_of(s, self.remote, mid)
        chips = []
        if side:                          # orange for the one that matters to other people: everyone needs it
            style = ("#35200F", ORANGE) if side == "both" else ("#16284F", BLUE_HI)
            chips.append((dict(browse.SIDES)[side],) + style)
        chips += [(dict(browse.TAGS)[t], "#1B2748", MUTED) for t in tags]

        def width(text):
            return self.f_tiny.measure(text) / self.scale + 14
        for n, (text, fill, ink) in enumerate(chips):
            left = len(chips) - n - 1
            reserve = S(width("+%d" % left) + 5) if left else 0
            if x + S(width(text)) + reserve > limit:
                text, fill, ink, left = "+%d" % (left + 1), "#1B2748", MUTED, -1
                if x + S(width(text)) > limit:
                    break
            w = width(text)
            c.create_image(x, S(54), anchor="w", image=self.art.box(w, 17, 8, fill, None), tags="chip")
            c.create_text(x + S(w) // 2, S(54), text=text, fill=ink, font=self.f_tiny, tags="chip")
            x += S(w + 5)
            if left < 0:
                break
        return x + (S(8) if chips else 0)

    def tip_above(self, widget, text):
        """Name a button when the pointer is on it; above it, for buttons along the bottom of the window."""
        def show(_e):
            self.show_tip(widget, widget.winfo_width() // 2, 0, text, above=True)
        widget.bind("<Enter>", show, add="+")
        widget.bind("<Leave>", lambda e: self.hide_tip(), add="+")

    def show_tip(self, widget, x, y, text, above=False):
        """A small name label centred under (or above) the point (x, y) of a widget."""
        self.hide_tip()
        self.tip = tk.Label(self, text=text, bg=PANEL_HI, fg=TEXT, font=self.f_small, padx=8, pady=3,
                            highlightthickness=1, highlightbackground=BORDER)
        self.tip.place(x=widget.winfo_rootx() - self.winfo_rootx() + x,
                       y=widget.winfo_rooty() - self.winfo_rooty() + y + self.S(-3 if above else 3),
                       anchor="s" if above else "n")
        self.tip.lift()

    def hide_tip(self):
        if self.tip:
            self.tip.destroy()
            self.tip = None

    def _card_clicked(self, event, mid):
        if "control" not in event.widget.gettags("current"):         # the on/off switch has its own job
            self.select(mid)

    def paint_card(self, s, mid):
        """Draw (or redraw) one mod's card; the picked one is outlined, and on narrow windows shows its details."""
        from . import details
        S = self.S
        c, width = self.cards[mid], self.card_width
        overridden, by_priority = self.card_context
        overridden = overridden.get(mid, {})
        rank = by_priority.index(mid) if mid in by_priority else None
        n_installed = len(by_priority)
        self.hide_tip()
        for child in c.winfo_children():
            child.destroy()
        c.delete("all")
        inst, rem = s["installed"].get(mid), self.remote.get(mid)
        data = details.info(s, self.remote, mid)
        man, name, desc = data["manifest"], data["name"], data["description"]
        on = mid in s["enabled"]
        update = mid in catalog.updates(s, self.remote)
        picked = mid == self.selected
        store = self.filters.tab == "store"          # the store only installs; managing happens under Installed
        manage = bool(inst) and not store
        back = c.create_image(0, 0, anchor="nw")
        c.create_image(S(10), S(10), anchor="nw", image=self.art.photo(self.icon_path(s, mid, man), 56, 56, radius=10))
        tx, mid_y = S(80), S(CARD_H // 2)
        # controls, laid out from the right in one row
        x = width - S(18)
        if manage:
            sw = c.create_image(x, mid_y, anchor="e", image=self.art.switch(on), tags="control")
            c.tag_bind(sw, "<Button-1>", lambda e, m=mid, o=on: self.toggle(m, not o))
            c.tag_bind(sw, "<Enter>", lambda e: c.configure(cursor="hand2"))
            c.tag_bind(sw, "<Leave>", lambda e: c.configure(cursor=""))
            c.create_text(x - S(54), mid_y, anchor="e", text="On" if on else "Off", fill=TEXT if on else DIM,
                          font=self.f_small)
            x -= S(90)
        if manage:                                                  # frameless icons: remove, then settings
            self.icon_buttons.add(c, x, mid_y, "remove", "Remove", lambda m=mid: self.on_remove(m))
            x -= S(36)
            if man and man.get("options"):
                self.icon_buttons.add(c, x, mid_y, "options", "Options", lambda m=mid: self.on_options(m))
            x -= S(36)                      # its place is kept without it, so the arrows line up down the list
        if manage and n_installed > 1:
            x -= S(8)
            for glyph, d in (("\u25bc", "down"), ("\u25b2", "up")):
                edge = (d == "up" and rank == 0) or (d == "down" and rank == n_installed - 1)
                b = Btn(c, self.art, glyph, (lambda m=mid, dd=d: self.move(m, dd)), "ghost", 26, 24, self.f_small, bg=PANEL)
                if edge:
                    b.itemconfigure(b.txt, fill=BORDER)
                    b.configure(cursor="")
                c.create_window(x, mid_y, anchor="e", window=b)
                x -= S(28)
            number = c.create_text(x - S(4), mid_y, anchor="e", text="Priority #%d" % (rank + 1), fill=DIM,
                                   font=self.f_tiny)
            x = c.bbox(number)[0] - S(10)
        if store and inst:
            done = c.create_text(x, mid_y, anchor="e", text="\u2714  Installed", fill=GREEN, font=self.f_btn,
                                 tags="installed-mark")
            x = c.bbox(done)[0]
        elif not inst or update:                                    # the one thing worth a real button
            b = Btn(c, self.art, "Update" if update else "Install",
                    lambda m=mid: self.install(m), "primary", 84, 30,
                    self.f_btn, bg=PANEL)
            c.create_window(x - S(4), mid_y, anchor="e", window=b)
            x -= int(b.cget("width")) + S(10)
        # name, version and status, in the room left of the controls
        room = x - tx - S(12)
        ver = ("v" + inst["version"]) if inst else ("v" + rem["version"] if rem else "")
        # under Installed, the version label opens the Versions window when there is anything else to pick
        switchable = manage and len(catalog.choices(s, self.remote, mid)) > 1
        if switchable:
            ver += "  \u25be"
        vw = self.f_tiny.measure(ver) / self.scale + 14 if ver else 0
        shown = name
        while len(shown) > 4 and self.f_title.measure(shown) + S(vw + 14) > room:
            shown = shown[:-2].rstrip("\u2026 ") + "\u2026"
        c.create_text(tx, S(26), anchor="w", text=shown, fill=TEXT, font=self.f_title)
        if ver:
            nx = tx + self.f_title.measure(shown) + S(10)
            tags = ("control", "version") if switchable else ()
            chip = c.create_image(nx, S(26), anchor="w", tags=tags,
                                  image=self.art.box(vw, 20, 10, "#1B2748", BORDER if switchable else None))
            c.create_text(nx + S(vw) / 2, S(26), text=ver, fill=TEXT if switchable else MUTED, font=self.f_tiny,
                          tags=tags)
            if switchable:
                def enter(_e, x=nx + S(vw) // 2):
                    c.configure(cursor="hand2")
                    self.show_tip(c, x, S(36), "Change version")

                def leave(_e):
                    c.configure(cursor="")
                    self.hide_tip()
                c.tag_bind("version", "<Enter>", enter)
                c.tag_bind("version", "<Leave>", leave)
                c.tag_bind("version", "<ButtonRelease-1>", lambda e, m=mid: self.on_versions(m))
        label, col = data["status"], data["status_colour"]
        c.create_oval(tx, S(50), tx + S(8), S(58), fill=col, width=0)
        c.create_text(tx + S(14), S(54), anchor="w", text=label, fill=col, font=self.f_tiny)
        after = tx + S(14) + self.f_tiny.measure(label) + S(14)
        after = self._category_chips(c, s, mid, after, x - S(8))
        if overridden and on and after + self.f_tiny.measure("partly overridden") < x - S(8):
            c.create_text(after, S(54), anchor="w", text="partly overridden", fill=ORANGE, font=self.f_tiny)
        height = S(CARD_H)
        c.fade = None
        if picked and not self.wide:                                # the drop-down details
            y = height + S(10)
            for body, colour in ((data["description"], TEXT), (data["details"], MUTED)):
                if body:
                    item = c.create_text(tx, y, anchor="nw", text=body, fill=colour, font=self.f_body,
                                         width=width - tx - S(24))
                    y = c.bbox(item)[3] + S(12)
            height = details.draw_facts(c, self, data["facts"], tx, y + S(4), width - tx - S(24), S(100)) + S(12)
        c.configure(height=height, cursor="")
        border = BLUE if picked else BORDER
        content = [c.bbox(item) for item in c.find_all() if item != back]
        drawn = details.card_background(S, width, height, S(CARD_H), PANEL, border, S(2) if picked else 1,
                                        [b for b in content if b])
        picture = ImageTk.PhotoImage(drawn, master=c)
        c.background = picture                                       # Tk needs the reference kept
        c.itemconfigure(back, image=picture)
        details.fade_history(c, drawn, lambda m=mid: self.on_mod_history(m))

    # ------------------------------------------------------------ actions
    def refresh_catalog(self, quiet=False):
        def work(lg):
            if not quiet:
                lg("fetching catalog…")
            try:
                errs = []
                cat = catalog.fetch_catalog(errors=errs)
                for e in errs:
                    lg("extra catalog skipped - " + e[:140])
            except Exception as e:
                self.q.put(("catalog_failed", None))
                if not quiet:
                    raise
                lg("Catalog not reachable (offline, or nothing is published there yet).")
                return
            icons = {m["id"]: catalog.fetch_icon(m) for m in cat["mods"]}
            self.icons.update({k: v for k, v in icons.items() if v})
            self.q.put(("catalog", {m["id"]: m for m in cat["mods"]}))
            lg("catalog: %d mod(s) available" % len(cat["mods"]))
        if quiet:
            threading.Thread(target=lambda: work(self.log), daemon=True).start()
        else:
            self.run(work)

    def move(self, mid, direction):
        def work(lg):
            s = state.load()
            state.move(s, mid, direction)
            state.save(s)
            lg("%s moved %s" % (mid, direction))
        self.run(work, mark_dirty=True)

    def toggle(self, mid, on):
        from . import deps
        s = state.load()
        if on:                                      # switching a mod on brings what it depends on with it
            return self._with_requirements(
                {mid: deps.manifest_of(s, mid) or {}}, [], s["installed"].get(mid, {}).get("name", mid),
                lambda: self.run(lambda lg: cli.do_set_enabled(mid, True, lg), mark_dirty=True),
                sizes=0, also_enable=[mid])
        users = deps.dependents(s, mid)
        if not users:
            return self.run(lambda lg: cli.do_set_enabled(mid, False, lg), mark_dirty=True)
        from . import dialogs
        if self.busy or self.modal:
            return
        subject, *rows = [self._mod_row(s, m, s["installed"][m]["version"],
                                        deps.installed_size(s, m, self.remote.get(m))) for m in [mid] + users]
        self.hide_tip()
        self.filters.close_menu()
        self.modal = dialogs.ModListDialog(self, dialogs.DISABLE, subject, rows, None,
                                           lambda: self._switch_off(users + [mid]))

    def _switch_off(self, ids):
        def work(lg):
            for m in ids:
                cli.do_set_enabled(m, False, lg)
        self.run(work, mark_dirty=True)

    def version_rows(self, s, mid):
        """The lines of the Versions window for one installed mod."""
        from . import deps, details
        choices = catalog.choices(s, self.remote, mid)
        current = s["installed"][mid]["version"]
        rows = []
        for c in choices:
            where, ver = c["where"], c["version"]
            notes = {"current": "Linked working folder" if s["installed"][mid].get("linked") else "On this computer",
                     "disk": "On this computer", "folder": "Your linked working folder",
                     "download": "Download \u00b7 %s" % details.format_size(c["size"]) if c["size"] else "Download"}
            action = "" if where == "current" else (
                "Roll back" if catalog.newer(current, ver) else "Update" if catalog.newer(ver, current) else "Use")
            problem = ""
            for user in (deps.dependents(s, mid) if action else []):           # enabled mods this version would break
                for dep, minimum in deps.requirements(deps.manifest_of(s, user)):
                    if dep == mid and deps.too_old(ver, minimum):
                        problem = "Too old for %s (needs %s or newer)" % (
                            s["installed"][user].get("name", user), minimum)
            rows.append({"key": c["key"], "title": "v%s%s" % (ver, "   \u00b7   Latest" if c["latest"] else ""),
                         "note": notes[where], "action": action, "problem": problem, "manifest": c["manifest"],
                         "size": c["size"]})
        return rows

    def on_versions(self, mid):
        from . import dialogs
        if self.busy or self.modal:
            return
        self.hide_tip()
        self.filters.close_menu()
        s = state.load()
        rows = self.version_rows(s, mid)
        name = s["installed"][mid].get("name", mid)

        def pick(key):
            row = next(r for r in rows if r["key"] == key)
            remote = dict(self.remote)
            switch = lambda lg: cli.do_switch(mid, key, lg, remote)
            alone = lambda: self.run(switch, mark_dirty=True)
            if mid not in state.load()["enabled"]:              # a mod that is off needs nothing yet
                return alone()
            self._with_requirements({mid: row["manifest"]}, [], "%s %s" % (name, row["title"].split()[0]), alone,
                                    sizes=row["size"], then=switch)
        self.modal = dialogs.VersionDialog(self, name, rows, bool(s["installed"][mid].get("held")), pick)

    def on_mod_history(self, mid):
        """The whole record of one mod, with what changed in each version."""
        from . import browse, dialogs
        if self.modal:
            return
        self.hide_tip()
        self.filters.close_menu()
        s = state.load()
        log = catalog.changelog(s, self.remote, mid)
        events = [dict(e, headline=history.describe(e), notes=history.notes(e, log))
                  for e in reversed(history.entries(mid))]
        self.modal = dialogs.ModHistoryDialog(self, browse.name_of(s, self.remote, mid), events)

    def on_history(self):
        from . import dialogs
        if self.modal:
            return
        self.hide_tip()
        self.filters.close_menu()
        self.modal = dialogs.HistoryDialog(self, history.timeline())

    def on_add_catalog(self):
        from tkinter import simpledialog
        url = simpledialog.askstring("Add catalog", "Catalog URL (https://…/catalog.json):", parent=self)
        if url:
            def work(lg):
                cli.do_add_catalog(url, lg)
                self.refresh_catalog(quiet=True)
            self.run(work)

    def on_install_file(self):
        from tkinter import filedialog
        f = filedialog.askopenfilename(title="Mod package", filetypes=[("Mod package", "*.zip")])
        if f:
            self._install_file(f)

    def on_remove(self, mid):
        from . import deps
        if self.busy or self.modal:
            return
        s = state.load()
        users = deps.dependents(s, mid, enabled_only=False)         # every mod that would be left broken

        def remove():
            def work(lg):
                s = state.load()
                for gone in users + [mid]:                           # the mods that need it go first
                    catalog.remove(gone, s)
                    state.save(s)
                    lg("removed %s" % gone)
            self.run(work, mark_dirty=True)
        from . import dialogs

        def row(m):
            return self._mod_row(s, m, s["installed"][m]["version"], deps.installed_size(s, m, self.remote.get(m)))
        subject, rows = row(mid), [row(m) for m in users]
        total = subject["size"] + sum(r["size"] for r in rows)
        self.hide_tip()
        self.filters.close_menu()
        self.modal = dialogs.ModListDialog(self, dialogs.REMOVE if users else dialogs.REMOVE_ONE, subject, rows,
                                           total, remove)

    def on_uninstall_all(self):
        from . import deps, dialogs
        if self.busy or self.modal:
            return
        s = state.load()
        rows = []
        for mid in reversed(state.ranked(s)):
            row = self._mod_row(s, mid, s["installed"][mid]["version"],
                                deps.installed_size(s, mid, self.remote.get(mid)))
            if s["installed"][mid].get("linked"):
                row["note"] = "linked folder, never deleted"
            rows.append(row)
        self.hide_tip()
        self.filters.close_menu()
        self.modal = dialogs.RemoveAllDialog(
            self, rows, sum(r["size"] for r in rows), launcher.status() != "none",
            lambda extras: self._remove_all(extras, delete=False),
            lambda extras: self._confirm_delete_all(rows, extras))

    def _confirm_delete_all(self, rows, extras):
        """Deleting can't be undone, so it asks once more, saying what it frees."""
        from . import dialogs
        self.modal = dialogs.ModListDialog(self, dialogs.DELETE_ALL, "%d installed" % len(rows), rows,
                                           cli.delete_size(), lambda: self._remove_all(extras, delete=True))

    def _remove_all(self, extras, delete):
        def work(lg):
            (cli.do_delete_all if delete else cli.do_uninstall_all)(lg, extras["exe"])
            self.dirty = self.applied_ok = False                     # nothing is "applied to the game" any more
            if extras["launcher"]:
                launcher.remove()
                lg("Steam launcher removed.")
            elif not delete:
                lg("Mods removed. If you set the Steam launch option, clear it too, or they return on the next Play.")
        self.run(work)

    def reinstall_launcher(self):
        try:
            launcher.install()
            self.log("Steam launcher reinstalled.")
        except launcher.LauncherError as e:
            self.log("error: %s" % e)
        self.refresh()
        self.after(8000, self.refresh)                      # an antivirus may remove it a few seconds later

    def on_launch_option(self):
        try:
            plan = cli.launch_plan(install=True)
        except launcher.LauncherError as e:
            self.log("error: %s" % e)
            messagebox.showerror("Steam launch option", str(e))
            return
        opt = plan["line"]
        self.after(8000, self.refresh)                      # notice if an antivirus removes the launcher
        if plan["mode"] == "basic":
            keep = "Apply here after changing your mods, then press Play in Steam."
        elif launcher.available():
            keep = "You can move or delete this program later and the game will still start."
        else:
            keep = ("Keep this program where it is. If you move or delete it, Steam can\u2019t start the game until you "
                    "update or clear that box.")
        note = cli.launch_plan_note(plan)
        self.log("Steam launch option: %s" % opt)           # also selectable here (Linux clipboards can empty on exit)
        self.clipboard_clear()
        self.clipboard_append(opt)
        if messagebox.askyesno(
                "Steam launch option",
                "Copied to the clipboard:\n\n%s\n\n"
                "Paste it into Splitgate \u2192 Properties \u2192 General \u2192 Launch Options, replacing what is there. "
                "%s\n\n%s\n\nOpen Splitgate's Properties in Steam now?"
                % (opt, ("Your mods are then applied every time you press Play." if plan["mode"] != "basic" else "")
                   + (" " + note if note else ""), keep)):
            try:
                osdep.open_external(cli.STEAM_PROPERTIES)
            except OSError as e:
                self.log("error: could not open Steam (%s). Open the game's Properties yourself." % e)

    def on_options(self, mid):
        from . import options_dialog
        if self.modal:
            return
        self.hide_tip()
        self.filters.close_menu()

        def save(changed):
            for key, value in changed.items():
                cli.do_set_option(mid, key, str(value), self.log)
            self.dirty, self.applied_ok = True, False
            self.refresh()
            if self.auto:
                self.run(cli.do_apply, clears_dirty=True)
            else:
                self.log("options saved - press \u201cApply to game\u201d")
        try:
            self.modal = options_dialog.OptionsDialog(self, mid, save)
        except RuntimeError as e:                           # e.g. the mod's folder has gone
            self.log("error: %s" % e)


def main():
    try:
        osdep.register_desktop_entry(asset("app_96.png"), paths.home())   # Linux build: appear in the app menu
    except OSError:
        pass                                                               # never stops the window from opening
    App().mainloop()
    return 0
