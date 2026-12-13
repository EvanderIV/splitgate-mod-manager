"""Bake the manager's UI art from the full-size source images.

    python tools/make_assets.py

Reads  assets/textures/*.jpg   (full-size originals; kept out of git and out of the exe)
Writes sgmm/assets/*           (medium-quality art that IS bundled into the exe: ~0.5 MB total)
"""
import os
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "assets", "textures")
OUT = os.path.join(HERE, "..", "sgmm", "assets")
BG = (11, 16, 32)  # UI background, must match gui.py


def load(name):
    return Image.open(os.path.join(SRC, name)).convert("RGB")


def cover(im, w, h, focus=(0.5, 0.5)):
    """Scale + crop to exactly w x h (like CSS object-fit: cover), cropping around `focus`."""
    s = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * s)), max(h, round(im.height * s))), Image.LANCZOS)
    x = min(max(round(focus[0] * im.width - w / 2), 0), im.width - w)
    y = min(max(round(focus[1] * im.height - h / 2), 0), im.height - h)
    return im.crop((x, y, x + w, y + h))


def save_jpg(im, name, q=78):
    im.save(os.path.join(OUT, name), "JPEG", quality=q, optimize=True, progressive=True)


def logo():
    """White wordmark with transparency, taken from the black-on-white logo at the top of card.jpg."""
    card = load("card.jpg")
    top = card.crop((0, 0, card.width, 215)).convert("L")   # wordmark is rows 49-204; the weapon starts below
    mask = top.point(lambda v: 255 if v < 120 else 0)
    box = mask.getbbox()
    pad = 6
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, top.width), min(box[3] + pad, top.height))
    g = top.crop(box)
    alpha = g.point(lambda v: max(0, min(255, int((235 - v) * 255 / 235 * 1.25))))
    out = Image.new("RGBA", g.size, (255, 255, 255, 0))
    out.putalpha(alpha)
    h = 72
    out = out.resize((round(out.width * h / out.height), h), Image.LANCZOS)
    out.save(os.path.join(OUT, "logo.png"), optimize=True)
    return out.size


def banner():
    """A full-width band of the arena shot. The manager scales and shades it to the window (sgmm/banner.py)."""
    save_jpg(load("olympus.jpg").crop((0, 270, 1920, 702)), "banner.jpg", 84)


def showcase():
    """Idle art for the side panel (the manager greys and tints it)."""
    save_jpg(cover(load("helix.jpg"), 1280, 720), "showcase.jpg", 70)


def thumbs():
    for name, src, focus in (("t_helix", "helix.jpg", (0.5, 0.5)), ("t_sandtown", "sandtown.jpg", (0.5, 0.5)),
                             ("t_olympus", "olympus.jpg", (0.5, 0.5)), ("t_portal", "through_enemy_portal.jpg", (0.7, 0.5)),
                             ("t_gun", "gun.jpg", (0.5, 0.62)), ("t_hero", "splash.jpg", (0.5, 0.55))):
        save_jpg(cover(load(src), 320, 180, focus), name + ".jpg", 76)


def icon():
    """Round crop of the portal ring from the key art, as a multi-size .ico."""
    sp = load("splash.jpg")
    cx, cy, r = 2540, 770, 430
    crop = sp.crop((cx - r, cy - r, cx + r, cy + r)).resize((512, 512), Image.LANCZOS)
    mask = Image.new("L", (512, 512), 0)
    ImageDraw.Draw(mask).ellipse((6, 6, 506, 506), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(1.2))
    rgba = crop.convert("RGBA")
    rgba.putalpha(mask)
    # thin accent ring so it still reads at 16 px
    ring = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    ImageDraw.Draw(ring).ellipse((3, 3, 509, 509), outline=(47, 123, 255, 255), width=14)
    rgba = Image.alpha_composite(rgba, ring)
    rgba.save(os.path.join(OUT, "app.ico"), sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    rgba.resize((96, 96), Image.LANCZOS).save(os.path.join(OUT, "app_96.png"))


def main():
    os.makedirs(OUT, exist_ok=True)
    print("logo", logo())
    banner()
    showcase()
    thumbs()
    icon()
    tot = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT))
    for f in sorted(os.listdir(OUT)):
        print("  %-16s %6.0f KB" % (f, os.path.getsize(os.path.join(OUT, f)) / 1024))
    print("total %.2f MB" % (tot / 1e6))


if __name__ == "__main__":
    sys.exit(main())
