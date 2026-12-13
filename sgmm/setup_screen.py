"""First-time setup: a full-window screen shown until the game accepts mods, so nobody installs a mod and wonders why
it does nothing. Step 1 patches the game (or skips), step 2 sets the Steam launch option (or skips).

The greeting and the text panel are drawn with Pillow (custom font, dot matrix, glow, vertical reveal). Tk has no
per-item transparency, so items "fade" by blending towards the background colour; leaving the screen uses real
window transparency, so the mod list shows through.
"""
import ctypes
import os
import time
import tkinter as tk
import tkinter.font as tkfont

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

from . import cli, compose, exepatch, launcher, osdep, paths
from .gui import BG, BLUE, BLUE_HI, DIM, MUTED, ORANGE, PANEL, PANEL_HI, TEXT, rgb

FRAME_MS = 15
PANEL_W, PANEL_H = 680, 210                                 # logical pixels
PANEL_FILL, DOT, EDGE, GLOW = "#060914", "#2A3F7C", "#5F97FF", "#3F74E8"


def needed(cfg=None):
    """True unless the game is verifiably patched (a game that can't be found or read counts as not set up)."""
    cfg = cfg or paths.load_config()
    game = paths.find_game(cfg)
    if not game:
        return True
    try:
        return exepatch.state(paths.exe_path(game)) != "patched"
    except OSError:
        return True


def mix(color, a):
    """`color` at opacity `a` over the background."""
    a = round(max(0.0, min(1.0, a)) * 24) / 24.0          # steps keep the image caches small
    return "#%02x%02x%02x" % tuple(int(round(b + (c - b) * a)) for b, c in zip(rgb(BG), rgb(color)))


def ease_out(p):
    return 1 - (1 - p) ** 5                               # fast start, long soft landing


def set_opacity(widget, value):
    """Real see-through for one widget: a layered child window (Windows 8 and later). False if Windows refuses."""
    try:
        user32 = ctypes.windll.user32
        hwnd = widget.winfo_id()
        style = user32.GetWindowLongW(hwnd, -20)                         # GWL_EXSTYLE
        if not style & 0x80000:                                          # WS_EX_LAYERED
            user32.SetWindowLongW(hwnd, -20, style | 0x80000)
        return bool(user32.SetLayeredWindowAttributes(hwnd, 0, int(round(255 * value)), 2))      # LWA_ALPHA
    except (AttributeError, OSError):
        return False


# ---------------------------------------------------------------- drawing (Pillow)
MONO = False                       # the player's "Monospace text" choice (look.apply sets it)
_MONO_FILES = {}


def _mono_font(size, bold):
    if bold not in _MONO_FILES:
        if os.name == "nt":
            name = "consolab.ttf" if bold else "consola.ttf"
            _MONO_FILES[bold] = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name)
        else:
            try:
                import subprocess
                wanted = "monospace:style=%s" % ("Bold" if bold else "Regular")
                _MONO_FILES[bold] = subprocess.run(
                    ["fc-match", "-f", "%{file}", wanted], timeout=5, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL).stdout.decode().strip()
            except (OSError, subprocess.SubprocessError):
                _MONO_FILES[bold] = ""
    try:
        return ImageFont.truetype(_MONO_FILES[bold], size)
    except OSError:
        return None


def tech_font(size, weight="Bold"):
    mono = _mono_font(size, weight == "Bold") if MONO else None
    if mono:
        return mono
    f = ImageFont.truetype(compose.resource("assets", "Orbitron.ttf"), size)
    f.set_variation_by_name(weight)
    return f


_BODY_FONTS = []


def _body_font_files():
    """Segoe UI on Windows; on Linux the desktop's own sans font (fc-match), then common ones. Orbitron (the
    fallback) has a slashed zero, so it reads oddly in small counts."""
    if not _BODY_FONTS:
        if os.name == "nt":
            _BODY_FONTS.append(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "segoeui.ttf"))
        else:
            try:
                import subprocess
                found = subprocess.run(["fc-match", "-f", "%{file}", "sans-serif:style=Regular"], timeout=5,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode().strip()
                if found:
                    _BODY_FONTS.append(found)
            except (OSError, subprocess.SubprocessError):
                pass
            _BODY_FONTS.extend(["/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
                                "/usr/share/fonts/noto/NotoSans-Regular.ttf",
                                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                                "/usr/share/fonts/TTF/DejaVuSans.ttf",
                                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"])
    return _BODY_FONTS


def body_font(size):
    mono = _mono_font(size, False) if MONO else None
    if mono:
        return mono
    for path in _body_font_files():
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return tech_font(size, "Regular")


def spaced(draw, cx, y, text, font, fill, tracking):
    """Draw `text` centred on cx with extra space between the letters."""
    widths = [font.getlength(ch) for ch in text]
    x = cx - (sum(widths) + tracking * (len(text) - 1)) / 2
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill)
        x += w + tracking


def wrap(text, font, width):
    lines, line = [], ""
    for word in text.split():
        trial = (line + " " + word).strip()
        if line and font.getlength(trial) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + [line]


def greeting_image(px):
    """'WELCOME TO' / the Splitgate logo / 'MOD MANAGER', on the background colour."""
    logo = Image.open(compose.resource("assets", "logo.png")).convert("RGBA")
    logo.putalpha(logo.getchannel("A").point(lambda a: max(0, a - 24) * 255 // 231))     # drop its faint backing box
    logo = logo.resize((px(360), round(logo.height * px(360) / logo.width)), Image.LANCZOS)
    w, h = px(640), px(44) + logo.height + px(40)
    im = Image.new("RGB", (w, h), rgb(BG))
    d = ImageDraw.Draw(im)
    spaced(d, w / 2, px(6), "WELCOME TO", tech_font(px(22), "Medium"), rgb(TEXT), px(7))
    im.paste(logo, ((w - logo.width) // 2, px(44)), logo)
    spaced(d, w / 2, px(44) + logo.height + px(8), "MOD MANAGER", tech_font(px(17)), rgb(BLUE_HI), px(9))
    return im


CALM = 0.5                       # how strong the dots stay near and under text and controls


def _dots(px, w, h, strength):
    """The dark dotted background, w x h pixels (one dot is drawn supersampled, so it stays round, then tiled)."""
    step, k = px(11), 3
    tile = Image.new("RGB", (step * k, step * k), rgb(PANEL_FILL))
    c, r = step * k / 2, px(1.4) * k
    ink = tuple(int(round(a + (b - a) * strength)) for a, b in zip(rgb(PANEL_FILL), rgb(DOT)))
    ImageDraw.Draw(tile).ellipse((c - r, c - r, c + r, c + r), fill=ink)
    tile = tile.resize((step, step), Image.LANCZOS)
    im = Image.new("RGB", (w, h), rgb(PANEL_FILL))
    for y in range(0, h, step):
        for x in range(0, w, step):
            im.paste(tile, (x, y))
    return im


def calm_mask(px, size, boxes):
    """White around each (x0, y0, x1, y1) box of content, with a soft edge: where the dots should step back."""
    mask = Image.new("L", size, 0)
    d = ImageDraw.Draw(mask)
    reach, soft = px(14), px(7)
    for x0, y0, x1, y1 in boxes:
        # drawn `soft` larger than needed, so that after blurring the whole reach is still at full strength
        grow = reach + soft
        d.rounded_rectangle((x0 - grow, y0 - grow, x1 + grow, y1 + grow), grow, fill=255)
    return mask.filter(ImageFilter.GaussianBlur(soft))


def dot_matrix(px, w, h, calm=()):
    """The dotted background; around the `calm` boxes (where text and controls sit) the dots are toned down."""
    im = _dots(px, w, h, 1.0)
    if calm:
        im.paste(_dots(px, w, h, CALM), (0, 0), calm_mask(px, (w, h), calm))
    return im


def panel_content(px, header, text):
    """The panel at full height, without its frame: dot matrix, mini-header, one or two sentences."""
    w, h = px(PANEL_W), px(PANEL_H)
    head, body = tech_font(px(21)), body_font(px(20))
    lines = wrap(text, body, w - px(90))
    line_h = px(31)
    top = (h - (px(52) + line_h * len(lines))) // 2
    headline = head.getlength(header.upper()) + px(3) * (len(header) - 1)
    boxes = [(w / 2 - headline / 2, top, w / 2 + headline / 2, top + px(38))]
    for i, line in enumerate(lines):
        half, y = body.getlength(line) / 2, top + px(52) + i * line_h
        boxes.append((w / 2 - half, y, w / 2 + half, y + px(24)))
    im = dot_matrix(px, w, h, boxes)
    d = ImageDraw.Draw(im)
    spaced(d, w / 2, top, header.upper(), head, rgb(BLUE_HI), px(3))
    d.rectangle((w // 2 - px(28), top + px(36), w // 2 + px(28), top + px(38)), fill=rgb(BLUE))
    for i, line in enumerate(lines):
        d.text((w / 2, top + px(52) + i * line_h), line, font=body, fill=rgb(TEXT), anchor="ma")
    return im


def panel_frame(px, content, opened):
    """The panel `opened` (0..1) of the way open: it grows from its middle line, revealing the content."""
    w, h = content.size
    out = Image.new("RGB", (w, h), rgb(BG))
    if opened <= 0:
        return out
    vh = max(px(3), int(round(h * opened)))
    top = (h - vh) // 2
    piece = content.crop((0, top, w, top + vh)).convert("RGBA")
    radius = min(px(10), vh // 2)
    glow = Image.new("RGBA", (w, vh), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    depth = px(26)
    for i in range(min(depth, vh // 2)):                    # light blue at the edge, fading quickly into the dark
        alpha = int(165 * (1 - i / depth) ** 2.4)
        g.rounded_rectangle((i, i, w - 1 - i, vh - 1 - i), max(0, radius - i), outline=rgb(GLOW) + (alpha,))
    piece.alpha_composite(glow)
    ImageDraw.Draw(piece).rounded_rectangle((0, 0, w - 1, vh - 1), radius, outline=rgb(EDGE), width=max(1, px(1)))
    mask = Image.new("L", (w, vh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, vh - 1), radius, fill=255)
    out.paste(piece, (0, top), mask)
    return out


# ---------------------------------------------------------------- the screen
class SetupScreen(tk.Canvas):
    STYLES = {"primary": (BLUE, BLUE_HI, "#FFFFFF", BLUE), "secondary": (BG, PANEL_HI, MUTED, BG)}

    def __init__(self, app, on_done=None):
        super().__init__(app, bg=BG, highlightthickness=0, bd=0)
        self.app, self.art, self.on_done = app, app.art, on_done
        self.step, self.working, self.opened = 1, False, False
        self.leaving = False
        self.rise, self.open, self.alpha = 0.0, 0.0, {"title": 0.0, "body": 0.0}
        self.jobs, self.cache = set(), {}
        self.buttons = []                                  # [tag, label, command, style, hovering]
        self.gm = {"offered": False, "on": False}         # the GameMode checkbox (step 2, Linux)
        self.greeting = greeting_image(self.art.px)
        self.f_button = (app.f_head.actual("family"), 14)
        self.f_message = (app.f_body.actual("family"), 12)
        below = self.art.px(app.title_height)                # the title bar stays usable above this screen
        self.place(x=0, y=below, relwidth=1, relheight=1, height=-below)
        self.bind("<Configure>", lambda e: self.paint())
        self._build()
        # greeting appears in the middle, floats to the top, then the panel opens and the buttons fade in
        self.tween(0.5, lambda p: self._fade("title", p))
        self.tween(1.25, self._float, delay=0.9)
        self.tween(0.75, self._unfold, delay=1.7)
        self.tween(0.5, lambda p: self._fade("body", p), delay=2.15)

    # ------------------------------------------------------------ animation
    def tween(self, seconds, apply, done=None, delay=0.0):
        start = time.perf_counter() + delay

        def tick():
            self.jobs.discard(job[0])
            p = (time.perf_counter() - start) / seconds
            if p >= 0:
                apply(min(1.0, p))
                self.paint()
            if p < 1:
                schedule()
            elif done:
                done()

        job = [None]

        def schedule():
            job[0] = self.after(FRAME_MS, tick)
            self.jobs.add(job[0])
        schedule()

    def _fade(self, group, value):
        self.alpha[group] = value

    def _float(self, p):
        self.rise = ease_out(p)

    def _unfold(self, p):
        self.open = ease_out(p)

    def _close(self, then, leaving=False):
        """Fold the panel away, then call `then`. Between steps the buttons fade out; when leaving, the whole screen
        fades out over the same time and reveals the window underneath."""
        open_from, body = self.open, self.alpha["body"]

        def apply(p):
            self.open = open_from * (1 - p * p)
            if not (leaving and set_opacity(self, 1 - p)):
                self.alpha["body"] = body * (1 - p)
        self.tween(0.32, apply, done=then)

    def _reveal(self):
        self.tween(0.65, self._unfold, delay=0.08)
        self.tween(0.45, lambda p: self._fade("body", p), delay=0.4)

    def destroy(self):
        for j in list(self.jobs):
            self.after_cancel(j)
        self.jobs.clear()
        super().destroy()

    # ------------------------------------------------------------ content
    @staticmethod
    def launch_mode():
        """cli.launch_plan's mode ('basic' on Flatpak/Snap Steam); Windows never needs to read Steam for this."""
        if osdep.WINDOWS:
            return "launcher"
        try:
            return cli.launch_plan()["mode"]
        except Exception:
            return None

    def texts(self):
        if self.step == 1:
            return {
                "header": "First-Time Setup",
                "text": "Organize and update your favorite mods to keep it fresh in the arena. "
                        "Close Splitgate, then set up your game.",
                "buttons": [("Set up my game", self.do_patch, "primary"), ("Skip", self.to_step_two, "secondary")],
            }
        basic = self.launch_mode() == "basic"
        if not self.opened:
            return {
                "header": "Steam Launch Options",
                "text": "Copy our launch line into Splitgate\u2019s properties, " + (
                    "so the game starts the way your mods need. Your mods apply whenever you change them here."
                    if basic else "so your mods apply every time you press Play."),
                "buttons": [("Open Steam properties", self.open_steam, "primary"), ("Skip", self.finish, "secondary")],
            }
        return {
            "header": "Paste and Play",
            "text": "Paste into Launch Options with Ctrl+V, replacing what is there. " + (
                "Then apply your mods here before you play." if basic else
                "You can move this program later and the game will still start." if launcher.available() else
                "Keep this program where it is, or Steam can\u2019t start the game."),
            "buttons": [("Done", self.finish, "primary"), ("Open again", self.open_steam, "secondary")],
        }

    def _build(self):
        self.delete("all")
        t = self.texts()
        self.panel = panel_content(self.art.px, t["header"], t["text"])
        self.cache = {k: v for k, v in self.cache.items() if k[0] == "title"}
        self.create_image(0, 0, tags="greeting")
        self.create_image(0, 0, tags="panel")
        self.create_text(0, 0, text="", font=self.f_message, width=self.art.px(PANEL_W), justify="center",
                         anchor="n", tags="message")
        self.buttons = []
        for i, (label, command, style) in enumerate(t["buttons"]):          # primary first = on top
            tag = "btn%d" % i
            self.create_image(0, 0, tags=(tag, tag + "i"))
            self.create_text(0, 0, text=label, font=self.f_button, tags=(tag, tag + "t"))
            b = [tag, label, command, style, False]
            self.buttons.append(b)
            self.tag_bind(tag, "<Enter>", lambda e, b=b: self._hover(b, True))
            self.tag_bind(tag, "<Leave>", lambda e, b=b: self._hover(b, False))
            self.tag_bind(tag, "<ButtonRelease-1>", lambda e, b=b: self.press(b[1]))
        # step 2 on Linux: a GameMode checkbox, if gamemoderun is available or already in the player's option
        self.gm = self.app.gamemode_offer() if self.step == 2 else {"offered": False, "on": False}
        if self.gm["offered"]:
            label = "Start the game with GameMode (gamemoderun)"
            self.gm_text_w = tkfont.Font(font=self.f_message).measure(label)
            self.create_image(0, 0, tags=("gm", "gmbox"))
            self.create_line(0, 0, 0, 0, tags=("gm", "gmtick"), width=self.art.px(2))
            self.create_text(0, 0, text=label, font=self.f_message, anchor="w", tags=("gm", "gmtext"))
            self.tag_bind("gm", "<Enter>", lambda e: self.configure(cursor="hand2") if self.ready() else None)
            self.tag_bind("gm", "<Leave>", lambda e: self.configure(cursor=""))
            self.tag_bind("gm", "<ButtonRelease-1>", lambda e: self.toggle_gamemode())
        self.paint()

    def toggle_gamemode(self):
        if not self.ready():
            return
        self.gm["on"] = not self.gm["on"]
        line = cli.set_gamemode(self.gm["on"], self.app.log)
        if self.opened:                                    # already copied once: copy the new line for pasting again
            self.app.clipboard_clear()
            self.app.clipboard_append(line)
            self.message("GameMode %s. Copied again: paste it into Launch Options, replacing what is there."
                         % ("on" if self.gm["on"] else "off"), MUTED)
        if getattr(self.app, "gamemode_sw", None) is not None:      # keep the main window's switch in step
            self.app.gamemode = self.gm["on"]
            self.app.gamemode_sw.config(image=self.art.switch(self.gm["on"]))
        self.paint()

    def _hover(self, b, on):
        b[4] = on
        self.configure(cursor="hand2" if on and self.ready() else "")
        self.paint()

    def ready(self):
        return not self.working and self.alpha["body"] > 0.6

    def press(self, label):
        """Run the button with this label (ignored while it is still fading in, or while work is running)."""
        if self.ready():
            for b in self.buttons:
                if b[1] == label:
                    b[2]()
                    return

    def message(self, text, color=ORANGE):
        self.message_color = color
        self.itemconfigure("message", text=text)
        self.paint()

    # ------------------------------------------------------------ painting
    def _photo(self, kind, value):
        key = (kind, round(value * 40))
        if key not in self.cache:
            v = key[1] / 40.0
            if kind == "title":
                im = Image.blend(Image.new("RGB", self.greeting.size, rgb(BG)), self.greeting, v)
            else:
                im = panel_frame(self.art.px, self.panel, v)
            self.cache[key] = ImageTk.PhotoImage(im, master=self)
        return self.cache[key]

    def paint(self):
        if not self.buttons:
            return
        S = self.art.px
        w, h = max(self.winfo_width(), S(900)), max(self.winfo_height(), S(620))
        cx = w // 2
        spare = max(0, h - S(760))
        top, middle = S(112) + spare // 5, h // 2 - S(10)
        a_body = self.alpha["body"]
        self.coords("greeting", cx, middle + (top - middle) * (self.rise if self.step == 1 else 1.0))
        self.itemconfigure("greeting", image=self._photo("title", self.alpha["title"]))
        panel_y = S(330) + spare // 3
        self.coords("panel", cx, panel_y)
        # the closed panel is a blank rectangle that would cover the greeting while it is still in the middle
        self.itemconfigure("panel", image=self._photo("panel", self.open), state="normal" if self.open > 0 else "hidden")
        panel_bottom = panel_y + S(PANEL_H) // 2
        self.coords("message", cx, panel_bottom + S(12))
        self.itemconfigure("message", fill=mix(getattr(self, "message_color", ORANGE), a_body))
        bw, bh, spacing = 270, 50, 66                       # stacked; the second sits a little further down
        by = panel_bottom + S(82)
        for i, (tag, _label, _cmd, style, hovering) in enumerate(self.buttons):
            fill, hover, fg, line = self.STYLES[style]
            if hovering and self.ready():
                fill = line = hover
            if self.working and not self.leaving:           # while leaving, the buttons keep their look
                fg = DIM
                if style == "primary":
                    fill, line = PANEL, PANEL
            y = by + i * S(spacing)
            self.coords(tag + "i", cx, y)
            self.coords(tag + "t", cx, y)
            if a_body > 0.02:
                self.itemconfigure(tag + "i", state="normal",
                                   image=self.art.box(bw, bh, 10, mix(fill, a_body), mix(line, a_body)))
                self.itemconfigure(tag + "t", state="normal", fill=mix(fg, a_body))
            else:
                self.itemconfigure(tag, state="hidden")
        if self.gm["offered"]:
            on, gy = self.gm["on"], by + len(self.buttons) * S(spacing) - S(8)
            x0 = cx - (S(26) + self.gm_text_w) // 2                 # box + gap + label, centred as a whole
            self.coords("gmbox", x0 + S(8), gy)
            self.coords("gmtick", x0 + S(4), gy, x0 + S(7), gy + S(3), x0 + S(13), gy - S(4))
            self.coords("gmtext", x0 + S(26), gy)
            if a_body > 0.02:
                self.itemconfigure("gmbox", state="normal", image=self.art.box(
                    16, 16, 4, mix(BLUE if on else BG, a_body), mix(BLUE if on else MUTED, a_body), 1))
                self.itemconfigure("gmtick", state="normal" if on else "hidden", fill=mix("#FFFFFF", a_body))
                self.itemconfigure("gmtext", state="normal", fill=mix(TEXT if on else MUTED, a_body))
            else:
                self.itemconfigure("gm", state="hidden")

    # ------------------------------------------------------------ actions
    def do_patch(self):
        self.working = True
        self.configure(cursor="")
        self.message("Setting up your game\u2026", MUTED)

        def work(lg):
            try:
                cli.do_patch(lg)
            except BaseException as e:
                reason = str(e)
                self.app.call_soon(lambda: self.patch_failed(reason))
                raise
            self.app.call_soon(self.patched)

        if not self.app.run(work, mark_dirty=True):
            self.patch_failed("The manager is still busy. Try again in a moment.")

    def patched(self):
        self.working = False
        self.to_step_two()

    def patch_failed(self, reason):
        self.working = False
        self.message("That didn\u2019t work: %s" % reason)

    def to_step_two(self):
        self.working = True                                # no clicks during the transition

        def swap():
            self.step, self.working, self.message_color = 2, False, ORANGE
            self._build()
            self._reveal()
        self._close(swap)

    def open_steam(self):
        try:
            line = cli.prepare_launch_option()             # installs the small launcher first
        except launcher.LauncherError as e:
            self.message(str(e))
            return
        self.app.clipboard_clear()
        self.app.clipboard_append(line)
        problem = ""
        try:
            osdep.open_external(cli.STEAM_PROPERTIES)
        except OSError as e:
            problem = "Copied, but Steam could not be opened (%s). Open Splitgate\u2019s Properties yourself." % e
        if self.opened:
            self.message(problem)
            return
        self.working = True

        def swap():
            self.opened, self.working = True, False
            self._build()
            if problem:
                self.message(problem)
            self._reveal()
        self._close(swap)

    def finish(self):
        self.working = self.leaving = True
        self.configure(cursor="")
        self.app.refresh()                                 # bring the window underneath up to date before it shows

        def close():
            self.destroy()
            if self.on_done:
                self.on_done()
        self._close(close, leaving=True)
