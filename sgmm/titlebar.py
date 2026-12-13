"""The window's own title bar, replacing the standard Windows one.

The window stays an ordinary resizable window (taskbar entry, edge resizing, snapping, minimise animation); only
its caption is switched off, and dragging our bar is handed to Windows as if it were the real caption.

Windows still reserves a resize strip above a captionless window, so the window procedure is wrapped to give that
strip to our bar (WM_NCCALCSIZE); the bar then offers the top-edge resizing itself.
"""
import ctypes
import os
import tkinter as tk

try:
    from ctypes import wintypes          # Windows only; on Linux install() keeps the window manager's title bar
except (ImportError, ValueError):
    wintypes = None

from PIL import Image, ImageDraw, ImageTk

from .gui import BG, BLUE, BORDER, ORANGE, TEXT, asset, rgb
from .setup_screen import CALM, spaced, tech_font

HEIGHT = 38                                          # logical pixels
BAR, DOTS, BUTTON_HOVER, CLOSE_HOVER = "#060914", "#16213F", "#1B2850", "#C8283C"
BUTTON_W = 46

GWL_STYLE, WS_CAPTION, WS_THICKFRAME, WS_BOXES = -16, 0x00C00000, 0x00040000, 0x000B0000
SWP_FRAME_ONLY = 0x0001 | 0x0002 | 0x0004 | 0x0020   # no size, no move, no z-order, frame changed
WM_NCLBUTTONDOWN, HTCAPTION, HTTOP, HTTOPLEFT, HTTOPRIGHT = 0x00A1, 2, 12, 13, 14
WM_NCCALCSIZE, WM_NCDESTROY, WM_GETMINMAXINFO, GWLP_WNDPROC = 0x0083, 0x0082, 0x0024, -4
GRIP = 4                                             # logical pixels at the top edge that resize the window


def _hwnd(window):
    """The real top-level window around a Tk window."""
    user32 = ctypes.windll.user32
    user32.GetParent.restype = wintypes.HWND
    user32.GetParent.argtypes = [wintypes.HWND]
    return user32.GetParent(window.winfo_id()) or window.winfo_id()


def darken_frame(window, border=None):
    """Colour whatever Windows still draws around a window (its border; the caption of dialogs). Best effort:
    colours need Windows 11, dark mode Windows 10."""
    try:
        window.update_idletasks()
        hwnd = wintypes.HWND(_hwnd(window))
        border = _colorref(BORDER) if border is None else border
        for attribute, value in ((20, 1), (35, _colorref(BAR)), (36, _colorref(TEXT)), (34, border)):
            data = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(data), ctypes.sizeof(data))
    except (AttributeError, OSError):
        pass


def _colorref(color):
    r, g, b = rgb(color)
    return r | g << 8 | b << 16


def remove_caption(window):
    """Switch the standard title bar off. False (and nothing changed) if that is not possible here."""
    try:
        window.update_idletasks()
        user32 = ctypes.windll.user32
        hwnd = wintypes.HWND(_hwnd(window))
        style = user32.GetWindowLongW(hwnd, GWL_STYLE)
        if not style:
            return False
        wanted = (style & ~WS_CAPTION) | WS_THICKFRAME | WS_BOXES
        if wanted != style:
            user32.SetWindowLongW(hwnd, GWL_STYLE, wanted)
            user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_FRAME_ONLY)
        return True
    except (AttributeError, OSError):
        return False


class TitleBar(tk.Canvas):
    def __init__(self, app):
        self.app, self.s = app, app.scale
        super().__init__(app, height=self.px(HEIGHT), bg=BAR, highlightthickness=0, bd=0)
        self.hover, self.press, self.cache = None, None, {}
        icon = Image.open(asset("app_96.png")).convert("RGBA").resize((self.px(20), self.px(20)), Image.LANCZOS)
        self.icon = ImageTk.PhotoImage(icon, master=self)
        self.title = ImageTk.PhotoImage(self._title_image(), master=self)
        self.bind("<Configure>", lambda e: self.paint())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._hover(None))
        self.bind("<ButtonPress-1>", self._down)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._up)
        self.bind("<Double-Button-1>", lambda e: self.toggle_zoom() if self._button_at(e.x, e.y) is None else None)
        app.bind("<Configure>", self._window_changed, add="+")
        app.bind("<Map>", lambda e: remove_caption(app) if e.widget is app else None, add="+")

    def px(self, v):
        return max(1, int(round(v * self.s)))

    def restyle(self):
        """The appearance choices changed: draw the title and the backdrop afresh."""
        self.title = ImageTk.PhotoImage(self._title_image(), master=self)
        self.cache = {}
        self.paint()

    # ------------------------------------------------------------ drawing
    def _title_image(self):
        """'SPLITGATE // MOD MANAGER' in the tech font, the slashes in the two portal colours."""
        px = self.px
        im = Image.new("RGBA", (px(330), px(20)), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        bold, medium = tech_font(px(13)), tech_font(px(12), "Medium")
        x = 0
        for text, font, color, tracking in (("SPLITGATE", bold, TEXT, 2), ("  /", bold, BLUE, 1),
                                            ("/  ", bold, ORANGE, 1), ("MOD MANAGER", medium, "#8FA0C8", 2)):
            width = sum(font.getlength(c) for c in text) + px(tracking) * (len(text) - 1)
            spaced(d, x + width / 2, px(2), text, font, rgb(color), px(tracking))
            x += width + px(tracking)
        return im.crop((0, 0, int(x) + 1, im.height))

    def _backdrop(self, w):
        """Dot matrix fading out from the left, and a blue-to-orange portal line along the bottom."""
        if w not in self.cache:
            px, h = self.px, self.px(HEIGHT)
            im = Image.new("RGB", (w, h), rgb(BAR))
            d = ImageDraw.Draw(im)
            reach = px(520)
            for x in range(px(4), min(w, reach), px(7)):
                strength = 1 - x / reach
                if x < px(44) + self.title.width() + px(12):      # behind the icon and title
                    strength *= CALM
                color = tuple(int(b + (c - b) * strength) for b, c in zip(rgb(BAR), rgb(DOTS)))
                for y in range(px(5), h - px(4), px(7)):
                    d.rectangle((x, y, x + px(1), y + px(1)), fill=color)
            blue, dark, orange = rgb(BLUE), rgb(BG), rgb(ORANGE)
            for x in range(w):
                t = x / max(1, w - 1)
                a, b, u = (blue, dark, t * 2) if t < 0.5 else (dark, orange, t * 2 - 1)
                color = tuple(int(i + (j - i) * u ** 1.5 if t < 0.5 else i + (j - i) * u ** 2) for i, j in zip(a, b))
                d.line((x, h - px(2), x, h), fill=color)
            self.cache = {w: ImageTk.PhotoImage(im, master=self)}
        return self.cache[w]

    def paint(self):
        w, h, px = self.winfo_width(), self.px(HEIGHT), self.px
        if w < 10:
            return
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._backdrop(w))
        self.create_image(px(14), h // 2 - px(1), anchor="w", image=self.icon)
        self.create_image(px(44), h // 2 - px(1), anchor="w", image=self.title)
        for i, name in enumerate(("close", "zoom", "minimise")):
            x1 = w - i * px(BUTTON_W)
            x0, cx, cy, r = x1 - px(BUTTON_W), x1 - px(BUTTON_W) // 2, (h - px(2)) // 2, px(5)
            hot = self.hover == name
            if hot:
                self.create_rectangle(x0, 0, x1, h - px(2), width=0, fill=CLOSE_HOVER if name == "close" else BUTTON_HOVER)
            line = {"fill": "#FFFFFF" if hot else "#8FA0C8", "width": max(1, px(1.3))}
            if name == "close":
                self.create_line(cx - r, cy - r, cx + r + 1, cy + r + 1, **line)
                self.create_line(cx - r, cy + r, cx + r + 1, cy - r - 1, **line)
            elif name == "minimise":
                self.create_line(cx - r, cy, cx + r + 1, cy, **line)
            else:
                box = {"outline": line["fill"], "width": line["width"]}
                if self.app.state() == "zoomed":                        # two overlapping squares: "restore"
                    o = px(3)
                    self.create_line(cx - r + o, cy - r + o, cx - r + o, cy - r, cx + r, cy - r, cx + r, cy + r - o,
                                     cx + r - o, cy + r - o, **line)
                    self.create_rectangle(cx - r, cy - r + o, cx + r - o, cy + r, **box)
                else:
                    self.create_rectangle(cx - r, cy - r, cx + r, cy + r, **box)

    # ------------------------------------------------------------ behaviour
    def _button_at(self, x, y):
        from_right = (self.winfo_width() - x) // self.px(BUTTON_W)
        return ("close", "zoom", "minimise")[from_right] if 0 <= from_right < 3 else None

    def _hover(self, name):
        if name != self.hover:
            self.hover = name
            self.paint()

    def _down(self, event):
        edge = self._edge_at(event.x, event.y)
        if edge:
            self.press = None
            self._hand_to_windows(edge, event)
            return
        self.press = (self._button_at(event.x, event.y), event.x_root, event.y_root)

    def _drag(self, event):
        if not self.press or self.press[0] is not None:
            return
        _name, x, y = self.press
        if abs(event.x_root - x) + abs(event.y_root - y) < 4:        # leave room for a double-click
            return
        self.press = None
        self._hand_to_windows(HTCAPTION, event)                     # moving, snapping, un-maximising

    def _hand_to_windows(self, part, event):
        """Let Windows move or resize the window. Posted, not sent: it runs its own loop until the button is
        released, which must not start inside a Tk callback."""
        user32 = ctypes.windll.user32
        user32.ReleaseCapture()
        position = ctypes.c_long((event.y_root & 0xFFFF) << 16 | (event.x_root & 0xFFFF)).value
        user32.PostMessageW(wintypes.HWND(_hwnd(self.app)), WM_NCLBUTTONDOWN, part, wintypes.LPARAM(position))

    def _up(self, event):
        name = self.press[0] if self.press else None
        self.press = None
        if name and name == self._button_at(event.x, event.y) and 0 <= event.y < self.winfo_height():
            {"close": self.app.on_close, "zoom": self.toggle_zoom, "minimise": self.app.iconify}[name]()

    def toggle_zoom(self):
        self.app.state("normal" if self.app.state() == "zoomed" else "zoomed")

    def _window_changed(self, event):
        if event.widget is self.app:
            self.after_idle(self.paint)                             # the maximise button changes its picture

    def _edge_at(self, x, y):
        """Which resize edge of the window is under the pointer (None over the buttons, or when maximised)."""
        if y >= self.px(GRIP) or self._button_at(x, y) is not None or self.app.state() == "zoomed":
            return None
        return HTTOPLEFT if x < self.px(GRIP * 3) else HTTOP

    def _motion(self, event):
        edge = self._edge_at(event.x, event.y)
        self.configure(cursor={HTTOP: "sb_v_double_arrow", HTTOPLEFT: "size_nw_se"}.get(edge, ""))
        self._hover(self._button_at(event.x, event.y))


def _work_area(hwnd):
    areas = _monitor(hwnd)
    return areas[1] if areas else None


def _maximised_area(hwnd):
    """Where a maximised window goes: the work area. With an auto-hiding taskbar that is the whole monitor, so one
    row is left free, otherwise the taskbar could not be summoned."""
    areas = _monitor(hwnd)
    if not areas:
        return None
    monitor, work = areas
    if (work.left, work.top, work.right, work.bottom) == (monitor.left, monitor.top, monitor.right, monitor.bottom):
        work.bottom -= 1
    return work


def _monitor(hwnd):
    """(whole area, work area) of the monitor the window is on."""
    class MonitorInfo(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD)]
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
    handle = user32.MonitorFromWindow(wintypes.HWND(hwnd), 2)            # nearest monitor
    return (info.monitor, info.work) if user32.GetMonitorInfoW(handle, ctypes.byref(info)) else None


_WNDPROC = (ctypes.WINFUNCTYPE(wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
            if os.name == "nt" else None)
_hooks = {}                                                  # hwnd -> callback; Windows calls it, so keep it alive


def claim_top_edge(window):
    """Make the window's contents start at its very top edge (and exactly fill the work area when maximised)."""
    hwnd = _hwnd(window)
    if hwnd in _hooks:
        return True
    user32 = ctypes.windll.user32
    setter = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    setter.restype, setter.argtypes = ctypes.c_void_p, [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    call = user32.CallWindowProcW
    call.restype = wintypes.LPARAM
    call.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    original = []

    # Keep this tiny and never call Tk from it: it runs inside Windows' message handling.
    def procedure(handle, message, wparam, lparam):
        if message == WM_NCCALCSIZE and lparam:
            rect = wintypes.RECT.from_address(lparam)         # the proposed window; on return, its contents
            top = rect.top
            result = call(original[0], handle, message, wparam, lparam)
            work = _maximised_area(handle) if user32.IsZoomed(wintypes.HWND(handle)) else None
            if work:
                rect.left, rect.top, rect.right, rect.bottom = work.left, work.top, work.right, work.bottom
            else:
                rect.top = top
            return result
        if message == WM_GETMINMAXINFO and lparam:
            result = call(original[0], handle, message, wparam, lparam)
            monitor, work = _monitor(handle), _maximised_area(handle)
            if monitor and work:
                # the window itself (not just its contents) must stop at the taskbar, or it covers it with black.
                # lparam: five POINTs - reserved, maximised size, maximised position (relative to the monitor), ...
                points = (wintypes.POINT * 5).from_address(lparam)
                points[1].x, points[1].y = work.right - work.left, work.bottom - work.top
                points[2].x, points[2].y = work.left - monitor[0].left, work.top - monitor[0].top
            return result
        if message == WM_NCDESTROY:
            setter(handle, GWLP_WNDPROC, original[0])
        return call(original[0], handle, message, wparam, lparam)

    callback = _WNDPROC(procedure)
    previous = setter(hwnd, GWLP_WNDPROC, ctypes.cast(callback, ctypes.c_void_p))
    if not previous:
        return False
    original.append(previous)
    _hooks[hwnd] = callback
    user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, 0, 0, SWP_FRAME_ONLY)
    return True


def install(app):
    """Replace the standard title bar. Returns the bar, or None if the standard one had to stay (always on Linux)."""
    if os.name != "nt":
        return None
    darken_frame(app, border=-2)                     # -2: no border line above our bar
    if not remove_caption(app):
        return None
    claim_top_edge(app)
    return TitleBar(app)
