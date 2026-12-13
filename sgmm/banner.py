"""The header art. It fills whatever width the window has: the picture is scaled evenly (never stretched) and
trimmed top and bottom, then darkened behind the logo and faded into the window below.
"""
from PIL import Image, ImageFilter, ImageTk

from .gui import BG, asset, rgb

FOCUS_Y = 0.5                    # which height of the source picture stays centred when it is trimmed
LOGO_W, LOGO_X, LOGO_Y = 250, 36, 40                       # logical pixels


def background(source, w, h):
    """`source` scaled to cover w x h, with the shading that keeps the logo and the status chips readable."""
    scale = max(w / source.width, h / source.height)
    # the part of the source that will be visible (clamped: rounding must not push it outside the picture)
    sw, sh = min(w / scale, source.width), min(h / scale, source.height)
    left = max(0.0, (source.width - sw) / 2)
    top = max(0.0, min(source.height * FOCUS_Y - sh / 2, source.height - sh))
    im = source.resize((w, h), Image.BICUBIC, box=(left, top, left + sw, top + sh))
    flat = Image.new("RGB", (w, h), rgb(BG))
    side = Image.new("L", (w, 1))
    side.putdata([int(225 * max(0.0, 1 - x / (w * 0.55))) + 25 for x in range(w)])
    im = Image.composite(flat, im, side.resize((w, h)))
    fade = Image.new("L", (1, h))
    fade.putdata([max(0, min(255, int((y / h - 0.55) / 0.45 * 255))) for y in range(h)])
    return Image.composite(flat, im, fade.resize((w, h)))


def shadowed_logo(width, offset, blur):
    """The white wordmark on a soft dark shadow, as an RGBA image `blur * 3` larger on every side."""
    logo = Image.open(asset("logo.png")).convert("RGBA")
    logo.putalpha(logo.getchannel("A").point(lambda a: max(0, a - 24) * 255 // 231))     # drop its faint backing box
    logo = logo.resize((width, round(logo.height * width / logo.width)), Image.LANCZOS)
    pad = blur * 3
    size = (logo.width + pad * 2, logo.height + pad * 2)
    mask = Image.new("L", size, 0)
    mask.paste(logo.getchannel("A"), (pad + offset, pad + offset))
    mask = mask.filter(ImageFilter.GaussianBlur(blur)).point(lambda a: min(255, int(a * 1.7)))
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.putalpha(mask)
    over = Image.new("RGBA", size, (0, 0, 0, 0))
    over.paste(logo, (pad, pad))
    out.alpha_composite(over)
    return out


class Banner:
    """Keeps one image item on the header canvas matched to the canvas width."""

    def __init__(self, canvas, art, height):
        self.canvas, self.art, self.height = canvas, art, art.px(height)
        self.source = Image.open(asset("banner.jpg")).convert("RGB")
        self.blur = art.px(3)
        self.logo = shadowed_logo(art.px(LOGO_W), art.px(2), self.blur)
        self.item = canvas.create_image(0, 0, anchor="nw")
        self.width, self.photo, self.job = 0, None, None
        self.render(art.px(1020))
        canvas.bind("<Configure>", self._resized, add="+")

    def _resized(self, event):
        if event.width != self.width:
            if self.job:
                self.canvas.after_cancel(self.job)
            self.job = self.canvas.after(15, self.render, event.width)     # one redraw per burst of resizing

    def render(self, width):
        self.job, self.width = None, max(1, width)
        im = background(self.source, self.width, self.height)
        pad = self.blur * 3
        im.paste(self.logo, (self.art.px(LOGO_X) - pad, self.art.px(LOGO_Y) - pad), self.logo)
        self.photo = ImageTk.PhotoImage(im, master=self.canvas)
        self.canvas.itemconfigure(self.item, image=self.photo)
