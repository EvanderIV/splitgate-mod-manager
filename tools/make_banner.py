"""Builds docs/banner.png (1280x394): typographic key art in Orbitron.
Background: assets/textures/splash.jpg (1047 Games art, not in the repo; see docs/LICENSES.md item 2)."""
import os
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H = 1280, 640
NAVY, BLUE = (11, 27, 58), (22, 120, 235)

bg = Image.open(os.path.join(ROOT, "assets", "textures", "splash.jpg")).convert("RGB")
bg = bg.crop((0, 120, 3840, 2040)).resize((W, H), Image.LANCZOS)

# soften the left third so the type reads cleanly
veil = Image.new("RGBA", (W, H), (0, 0, 0, 0))
d = ImageDraw.Draw(veil)
for x in range(0, 560):
    d.line([(x, 0), (x, H)], fill=(255, 255, 255, int(150 * (1 - x / 560))))
img = Image.alpha_composite(bg.convert("RGBA"), veil)

font_path = os.path.join(ROOT, "sgmm", "assets", "Orbitron.ttf")
def font(size, weight):
    f = ImageFont.truetype(font_path, size)
    try: f.set_variation_by_axes([weight])
    except Exception: pass
    return f

d = ImageDraw.Draw(img)
x = 64
d.rectangle([x, 182, x + 84, 188], fill=BLUE)
d.text((x, 208), "SPLITGATE", font=font(66, 900), fill=NAVY)
d.text((x, 290), "MOD MANAGER", font=font(40, 700), fill=BLUE)
d.text((x, 358), "Install, stack, and switch mods", font=font(24, 500), fill=NAVY)
d.text((x, 394), "for Splitgate 1.", font=font(24, 500), fill=NAVY)
d.text((x, 440), "Active support for Windows and Linux", font=font(14, 500), fill=(120, 135, 160))
d.text((x, 472), "Unofficial. Not affiliated with 1047 Games.", font=font(14, 500), fill=(60, 75, 105))

# keep only the band between these rows of the 640 px-tall composition
TOP, BOTTOM = 111, 505
img = img.crop((0, TOP, W, BOTTOM))
H = BOTTOM - TOP
out = os.path.join(ROOT, "docs", "banner.png")
# rounded corners (GitHub's README can't round an image with CSS, so they are baked in as transparency)
R = 32
mask = Image.new("L", (W * 4, H * 4), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, W * 4 - 1, H * 4 - 1], radius=R * 4, fill=255)
img = img.convert("RGBA")
img.putalpha(mask.resize((W, H), Image.LANCZOS))
img.save(out, optimize=True)
print(out, os.path.getsize(out))
