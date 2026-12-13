"""A rounded drop-down panel that grows out of the button which opened it: one outline runs around both.

Tk has only rectangular widgets, so the canvas is clipped to the shape with a Windows region (what lies outside
stays live), and the curved edge is smoothed towards the window's dark background.
"""
import ctypes
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageTk

from .gui import BG, PANEL, rgb

OUTLINE = "#3D5CAE"
GAP, PAD, LINE = 7, 3, 1.4            # button-to-panel gap, tab margin around the button, outline (logical px)
RADIUS, TAB_RADIUS, FILLET = 14, 11, 9
K = 4                                 # supersampling


def shape_mask(size, panel, tab, radius, tab_radius, fillet, inset):
    """Mask (supersampled) of panel + tab, joined by inward curves, shrunk by `inset`. Boxes are (x0, y0, x1, y1)
    in supersampled pixels."""
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    px0, py0, px1, py1 = panel
    tx0, ty0, tx1, _ = tab
    i = inset
    d.rounded_rectangle((px0 + i, py0 + i, px1 - i - 1, py1 - i - 1), max(0, radius - i), fill=255)
    d.rounded_rectangle((tx0 + i, ty0 + i, tx1 - i - 1, py0 + radius + i), max(0, tab_radius - i), fill=255)
    for edge, side in ((tx0, -1), (tx1, 1)):                    # the two inward curves where the tab meets the panel
        cx, cy = edge + side * fillet, py0 - fillet
        corner = Image.new("L", size, 0)
        c = ImageDraw.Draw(corner)
        inner = edge - side * i                                 # the tab's (inset) side
        c.rectangle((min(cx, inner), cy, max(cx, inner) - 1, py0 + i), fill=255)
        r = fillet + i
        c.ellipse((cx - r, cy - r, cx + r, cy + r), fill=0)
        mask = ImageChops.lighter(mask, corner)
    return mask


def clip_window(widget, alpha):
    """Limit the widget to the pixels where `alpha` is non-zero. Silently stays rectangular if that fails."""
    try:
        gdi, user32 = ctypes.windll.gdi32, ctypes.windll.user32
        gdi.CreateRectRgn.restype = ctypes.c_void_p
        gdi.CombineRgn.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_int]
        gdi.DeleteObject.argtypes = [ctypes.c_void_p]
        user32.SetWindowRgn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        w, h = alpha.size
        data = alpha.point(lambda v: 255 if v > 8 else 0).tobytes()
        region = gdi.CreateRectRgn(0, 0, 0, 0)
        for y in range(h):
            row, x = data[y * w:(y + 1) * w], 0
            while True:
                start = row.find(b"\xff", x)
                if start < 0:
                    break
                end = row.find(b"\x00", start)
                end = w if end < 0 else end
                run = gdi.CreateRectRgn(start, y, end, y + 1)
                gdi.CombineRgn(region, region, run, 2)           # RGN_OR
                gdi.DeleteObject(run)
                x = end
        user32.SetWindowRgn(widget.winfo_id(), region, True)     # Windows owns the region from here on
    except (AttributeError, OSError):
        pass


class Popover(tk.Canvas):
    def __init__(self, app, button, width, height):
        """Show an empty panel (width x height, logical pixels) under `button`. Put contents at self.origin."""
        super().__init__(app, bg=PANEL, highlightthickness=0, bd=0)
        S = app.art.px
        bx = button.winfo_rootx() - app.winfo_rootx()
        by = button.winfo_rooty() - app.winfo_rooty()
        bw, bh = button.winfo_width(), button.winfo_height()
        w = S(width)
        # centred under the button, inside the window, leaving room beside the tab for both curves and corners
        margin = S(RADIUS + FILLET + PAD)
        x = bx + bw // 2 - w // 2
        x = max(S(8), min(x, app.winfo_width() - w - S(8)))
        x = max(bx + bw + margin - w, min(x, bx - margin))
        top = by - S(PAD)
        panel_top = by + bh + S(GAP) - top
        self.size = (w, panel_top + S(height))
        self.tab = (bx - S(PAD) - x, 0, bx + bw + S(PAD) - x, panel_top)
        self.origin = (0, panel_top)
        self.configure(width=self.size[0], height=self.size[1])

        big = (self.size[0] * K, self.size[1] * K)
        geometry = (big, (0, panel_top * K, big[0], big[1]), tuple(v * K for v in self.tab),
                    S(RADIUS) * K, S(TAB_RADIUS) * K, S(FILLET) * K)
        outer = shape_mask(*geometry, inset=0)
        inner = shape_mask(*geometry, inset=int(round(LINE * app.scale * K)))
        im = Image.composite(Image.new("RGB", big, rgb(OUTLINE)), Image.new("RGB", big, rgb(BG)), outer)
        im.paste(Image.new("RGB", big, rgb(PANEL)), (0, 0), inner)
        self.picture = ImageTk.PhotoImage(im.resize(self.size, Image.LANCZOS), master=self)
        self.create_image(0, 0, anchor="nw", image=self.picture)
        self.alpha = outer.resize(self.size, Image.LANCZOS)
        self.place(x=x, y=top)
        tk.Misc.lift(self)                                       # Canvas.lift would raise drawing items instead
        self.update_idletasks()
        clip_window(self, self.alpha)

    def in_tab(self, x, y):
        x0, y0, x1, y1 = self.tab
        return x0 <= x < x1 and y0 <= y < y1
