"""Small frameless icon buttons drawn straight onto a card: faint until the pointer is over them."""
import math

from PIL import Image, ImageDraw, ImageTk

from .gui import MUTED, RED, TEXT, rgb

SIZE = 32                          # logical pixels of the square that reacts to the pointer
METAL = "#AEB9CC"
IDLE, HOVER = 0.55, 1.0            # opacity
K = 4                              # supersampling


def _trash(d, u, fill):
    """u = one logical pixel in supersampled pixels."""
    line = int(1.8 * u)
    d.rounded_rectangle((12.5 * u, 6.5 * u, 19.5 * u, 11 * u), 1.5 * u, outline=fill, width=line)       # handle
    d.rounded_rectangle((7 * u, 9.5 * u, 25 * u, 11.8 * u), 1 * u, fill=fill)                           # lid
    d.line([(9.4 * u, 13.5 * u), (10.6 * u, 25 * u), (21.4 * u, 25 * u), (22.6 * u, 13.5 * u)],         # bin
           fill=fill, width=line, joint="curve")
    for x in (13.8, 18.2):
        d.line([(x * u, 15 * u), (x * u, 21.8 * u)], fill=fill, width=line)


def _gear(d, u, fill):
    centre, outer, root, teeth = 16 * u, 11 * u, 8.2 * u, 8
    points = []
    for i in range(teeth):
        turn = 2 * math.pi * i / teeth
        # each tooth: up the flank, across the top, down the other flank (in fractions of one pitch)
        for part, radius in ((-0.30, root), (-0.17, outer), (0.17, outer), (0.30, root)):
            angle = turn + part * 2 * math.pi / teeth
            points.append((centre + radius * math.cos(angle), centre + radius * math.sin(angle)))
    d.polygon(points, fill=fill)
    hole = 3.7 * u
    d.ellipse((centre - hole, centre - hole, centre + hole, centre + hole), fill=(0, 0, 0, 0))


def _info(d, u, fill):
    d.ellipse((8 * u, 8 * u, 24 * u, 24 * u), outline=fill, width=int(1.6 * u))
    d.ellipse((14.8 * u, 11.4 * u, 17.2 * u, 13.8 * u), fill=fill)                                      # the dot
    d.rounded_rectangle((15 * u, 15 * u, 17 * u, 20.8 * u), 1 * u, fill=fill)                           # the stem


def _bolt(d, u, fill):
    d.polygon([(x * u, y * u) for x, y in ((18.5, 3), (7, 18), (14.5, 18), (12.5, 29), (25, 13), (17, 13))], fill=fill)


def _folder(d, u, fill):
    line = int(2.2 * u)
    d.line([(x * u, y * u) for x, y in ((5, 12), (5, 7), (13, 7), (16, 10.5), (27, 10.5), (27, 25), (5, 25), (5, 12),
                                       (27, 12))], fill=fill, width=line, joint="curve")
    d.line([(5 * u, 12 * u), (5 * u, 14 * u)], fill=fill, width=line)             # closes the first corner cleanly


def _sliders(d, u, fill):
    line = int(2.2 * u)
    for y, knob in ((8.5, 20), (16, 11), (23.5, 17.5)):
        for x0, x1 in ((5, knob - 4.6), (knob + 4.6, 27)):                  # the track, broken around its knob
            if x1 > x0:
                d.line([(x0 * u, y * u), (x1 * u, y * u)], fill=fill, width=line)
        d.ellipse(((knob - 3.4) * u, (y - 3.4) * u, (knob + 3.4) * u, (y + 3.4) * u), outline=fill, width=line)


def kinds():
    """{kind: (how to draw it, its colour)}, in the current palette."""
    return {"remove": (_trash, RED), "options": (_gear, METAL), "info": (_info, METAL), "bolt": (_bolt, MUTED),
            "folder": (_folder, MUTED), "sliders": (_sliders, TEXT)}


KINDS = kinds()


def picture(kind, scale, opacity):
    draw, color = KINDS[kind]
    side = max(1, int(round(SIZE * scale)))
    im = Image.new("RGBA", (side * K, side * K), (0, 0, 0, 0))
    draw(ImageDraw.Draw(im), side * K / float(SIZE), rgb(color) + (255,))
    im = im.resize((side, side), Image.LANCZOS)
    im.putalpha(im.getchannel("A").point(lambda a: int(a * opacity)))
    return im


class IconButtons:
    """Puts icon buttons on canvases and shows their names on hover."""

    def __init__(self, app):
        self.app, self.cache = app, {}

    def _photo(self, kind, opacity):
        key = (kind, opacity)
        if key not in self.cache:
            self.cache[key] = ImageTk.PhotoImage(picture(kind, self.app.scale, opacity), master=self.app)
        return self.cache[key]

    def glyph(self, kind, size):
        """An icon to sit beside a word, `size` logical pixels square."""
        key = (kind, "glyph", size)
        if key not in self.cache:
            self.cache[key] = ImageTk.PhotoImage(picture(kind, self.app.scale * size / SIZE, 1.0), master=self.app)
        return self.cache[key]

    def add(self, canvas, x, y, kind, name, command):
        """An icon whose right edge is at x and middle at y (pixels). Returns the canvas item."""
        item = canvas.create_image(x, y, anchor="e", image=self._photo(kind, IDLE), tags=("control", "icon-" + kind))

        def hover(on):
            canvas.itemconfigure(item, image=self._photo(kind, HOVER if on else IDLE))
            canvas.configure(cursor="hand2" if on else "")
            if on:
                side = self.app.art.px(SIZE)
                self.app.show_tip(canvas, int(x) - side // 2, int(y) + side // 2, name)
            else:
                self.app.hide_tip()

        def press(_event):
            self.app.hide_tip()
            command()
        canvas.tag_bind(item, "<Enter>", lambda e: hover(True))
        canvas.tag_bind(item, "<Leave>", lambda e: hover(False))
        canvas.tag_bind(item, "<ButtonRelease-1>", press)
        return item
