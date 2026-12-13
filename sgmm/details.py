"""Everything known about one mod, and the two places that show it: the side panel (wide windows) and the
expanded part of a card (narrow windows).
"""
import tkinter as tk
from tkinter import font as tkfont

from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk

from . import browse, catalog, compose, deps, history, state
from .gui import BG, BLUE_HI, BORDER, DIM, GREEN, MUTED, ORANGE, RED, TEXT, asset, rgb
from .setup_screen import PANEL_FILL, dot_matrix, panel_frame, spaced, tech_font

PANEL_BG = PANEL_FILL


# ---------------------------------------------------------------- facts
def status(s, remote, mid, manifest):
    """(label, colour) for a mod's state."""
    if mid not in s["installed"]:
        return "Not installed", DIM
    if manifest is None:
        return "Mod files missing · remove it and install again", RED
    if mid in catalog.updates(s, remote):
        return "Update available (v%s)" % remote[mid]["version"], ORANGE
    held = " · version held" if s["installed"][mid].get("held") else ""
    if mid in s["enabled"]:
        problems = deps.unmet(s, mid)
        if problems:
            names = ", ".join(browse.name_of(s, remote, d) for d, _why in problems)
            return "Needs %s" % names, RED
        return "Enabled" + held, GREEN
    return "Installed · disabled" + held, MUTED


def _changes(manifest):
    """'music: lobby, match, menu' from the slots a mod's operations claim."""
    groups = {}
    for op in (manifest or {}).get("ops", []):
        if op.get("slot"):
            head, _, tail = op["slot"].partition(".")
            groups.setdefault(head, set()).add(tail.replace(".", " ") or head)
    return "; ".join("%s: %s" % (g, ", ".join(sorted(v))) for g, v in sorted(groups.items()))


def format_size(bytes_):
    if bytes_ >= 1e9:
        return "%.2f GB" % (bytes_ / 1e9)
    if bytes_ >= 1e5:
        return "%.1f MB" % (bytes_ / 1e6)
    return "%d KB" % max(1 if bytes_ else 0, bytes_ // 1000)


def info(s, remote, mid):
    inst, rem = s["installed"].get(mid), remote.get(mid, {})
    manifest = None
    if inst:
        try:
            manifest = state.manifest(s, mid)
        except Exception:
            manifest = None
    facts = []
    if inst:
        facts.append(("Installed", "v" + inst["version"]))
    if rem.get("version") and (not inst or rem["version"] != inst["version"]):
        facts.append(("Latest", "v" + rem["version"]))
    needs = deps.requirements(manifest or rem)
    if needs:
        why = dict(deps.unmet(s, mid)) if inst else {}
        facts.append(("Requires", ", ".join(
            browse.name_of(s, remote, d) + (" %s+" % v if v else "") + (" (%s)" % why[d] if d in why else "")
            for d, v in needs)))
    side, tags = browse.categories_of(s, remote, mid)
    if side:
        note = browse.SIDE_NOTES.get(side)
        facts.append(("Runs on", dict(browse.SIDES)[side] + (" (%s)" % note if note else "")))
    if tags:
        facts.append(("Tags", ", ".join(dict(browse.TAGS)[t] for t in tags)))
    facts.append(("Source", "Linked folder" if inst and inst.get("linked") else "Catalog" if rem else "Added from a file"))
    if rem.get("updated"):
        facts.append(("Updated", str(rem["updated"])[:10]))
    if "downloads" in rem:
        facts.append(("Downloads", "{:,}".format(browse.downloads_of(remote, mid))))
    size = rem.get("package", {}).get("size") or sum(f.get("size", 0) for f in (manifest or {}).get("files", []))
    if size:
        facts.append(("Size", format_size(size)))
    if inst and len(s["installed"]) > 1:
        order = list(reversed(state.ranked(s)))
        facts.append(("Priority", "#%d of %d" % (order.index(mid) + 1, len(order))))
    if _changes(manifest):
        facts.append(("Changes", _changes(manifest)))
    try:
        beaten = ["%s (by %s)" % (slot, winner) for slot, loser, winner in compose.active_ops(s)[1] if loser == mid]
    except Exception:                       # a broken mod elsewhere must not hide this one's details
        beaten = []
    if beaten:
        facts.append(("Overridden", "; ".join(beaten)))
    if manifest and manifest.get("options"):
        values = state.option_values(s, mid)
        from .options_dialog import show                    # the same "1.00x" the options panel shows
        facts.append(("Options", "; ".join("%s: %s" % (spec.get("label", k), show(spec, values.get(k)))
                                          for k, spec in manifest["options"].items())))
    before = history.previous_version(mid, inst["version"] if inst else None)
    if before:
        facts.append(("Previous", "v%s (replaced %s)" % before))
    record = history.lines(mid)                    # a preview: the rest is in the popup it opens
    if record:
        facts.append(("History", "\n".join(record)))
    label, colour = status(s, remote, mid, manifest)
    return {"id": mid, "manifest": manifest, "name": browse.name_of(s, remote, mid),
            "version": (inst or rem).get("version", ""),
            "description": browse.description_of(s, remote, mid),
            # optional longer flavour text a mod or catalog may provide
            "details": str((manifest or {}).get("details") or rem.get("details") or ""),
            "status": label, "status_colour": colour, "facts": facts}


def draw_facts(canvas, app, facts, x, y, width, key_width, fonts=None):
    """A two-column list drawn on a canvas from (x, y); returns the y below it. All lengths in pixels.
    The History fact is tagged "history" (it opens the full record); canvas.fade is the part of it that fade_history()
    should dim, or None."""
    key_font, value_font = fonts or (app.f_tiny, app.f_small)
    S = app.art.px
    canvas.fade = None
    for key, value in facts:
        record = key == "History"
        tags = ("control", "history") if record else ()
        canvas.create_text(x, y + S(1), anchor="nw", text=key.upper(), fill=MUTED if fonts else DIM, font=key_font,
                           tags=tags)
        item = canvas.create_text(x + key_width, y - S(2), anchor="nw", text=value, fill=TEXT, font=value_font,
                                  width=0 if record else max(S(80), width - key_width), tags=tags)
        left, top, right, bottom = canvas.bbox(item)
        if record:
            line = tkfont.Font(font=value_font).metrics("linespace")
            if value.count("\n") >= 2:                        # the third line trails off
                canvas.fade = (left, top + 2 * line, right, bottom)
            more = canvas.create_text(x + key_width, bottom + S(2), anchor="nw", text="Full history  \u203a",
                                      fill=BLUE_HI, font=value_font, tags=tags)
            bottom = canvas.bbox(more)[3]
        y = bottom + S(8)
    return y


def fade_history(canvas, background, open_):
    """After the background is in place: dim the third history line into it, and make the block open the popup.
    background: the PIL picture drawn at the canvas's (0, 0)."""
    if not canvas.find_withtag("history"):
        return
    if canvas.fade:
        left, top, right, bottom = canvas.fade
        cover = background.crop((left, top, right, bottom)).convert("RGBA")
        ramp = Image.new("L", (1, cover.height))
        ramp.putdata([int(40 + 215 * min(1.0, y / max(1.0, cover.height * 0.9))) for y in range(cover.height)])
        cover.putalpha(ramp.resize(cover.size))
        canvas.cover = ImageTk.PhotoImage(cover, master=canvas)              # Tk needs the reference kept
        canvas.create_image(left, top, anchor="nw", image=canvas.cover, tags=("control", "history", "fade"))
    canvas.tag_bind("history", "<Enter>", lambda e: canvas.configure(cursor="hand2"))
    canvas.tag_bind("history", "<Leave>", lambda e: canvas.configure(cursor=""))
    canvas.tag_bind("history", "<ButtonRelease-1>", lambda e: open_())


# ---------------------------------------------------------------- an expanded card
def card_background(px, width, height, header, fill, border, line, content=()):
    """A rounded card, `fill` down to `header`, then fading from `fill` into the dot matrix at the bottom."""
    im = Image.new("RGB", (width, height), rgb(fill))
    drop = height - header
    if drop > 0:
        fade = Image.new("L", (1, drop))
        fade.putdata([int(255 * min(1.0, y / max(1.0, drop * 0.85)) ** 1.2) for y in range(drop)])
        calm = [(x0, y0 - header, x1, y1 - header) for x0, y0, x1, y1 in content if y1 > header]
        im.paste(dot_matrix(px, width, drop, calm), (0, header), fade.resize((width, drop)))
    k, radius = 3, px(14)

    def rounded(inset):
        mask = Image.new("L", (width * k, height * k), 0)
        ImageDraw.Draw(mask).rounded_rectangle((inset * k, inset * k, (width - inset) * k - 1, (height - inset) * k - 1),
                                               (radius - inset) * k, fill=255)
        return mask.resize((width, height), Image.LANCZOS)
    frame = Image.composite(Image.new("RGB", im.size, rgb(border)), Image.new("RGB", im.size, rgb(BG)), rounded(0))
    frame.paste(im, (0, 0), rounded(line))
    return frame


# ---------------------------------------------------------------- side panel
class ModPanel(tk.Canvas):
    """The framed dot-matrix panel beside the list: decoration until a mod is picked, then its details."""

    def __init__(self, master, app):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0, width=1, height=1)
        self.app, self.mid, self.job, self.backgrounds = app, None, None, {}
        self.showcase = Image.open(asset("showcase.jpg")).convert("RGB")
        self.bind("<Configure>", self._resized)

    def _resized(self, _event):
        if self.job:
            self.after_cancel(self.job)
        self.job = self.after(20, self.paint)

    def show(self, mid):
        self.mid = mid
        self.paint()

    def _background(self, w, h, idle, content=()):
        key = (w, h, idle, tuple(content))
        if key not in self.backgrounds:
            px = self.app.art.px
            if idle:                                    # the label in the middle is all there is to read
                content = [(w // 2 - px(140), h // 2 - px(22), w // 2 + px(140), h // 2 + px(18))]
            im = dot_matrix(px, w, h, content)
            if idle:
                # a quiet piece of the arena: greyed, tinted navy and blue, fading out towards the edges
                art = ImageOps.fit(self.showcase, (w, h), Image.BILINEAR)
                art = ImageOps.colorize(ImageOps.grayscale(art), black=rgb(PANEL_BG), white=(120, 170, 255),
                                        mid=(40, 70, 135))
                mask = Image.new("L", (160, 100), 0)
                ImageDraw.Draw(mask).ellipse((8, 4, 152, 96), fill=150)
                mask = mask.filter(ImageFilter.GaussianBlur(18)).resize((w, h), Image.BILINEAR)
                im.paste(art, (0, 0), mask)
                d = ImageDraw.Draw(im)
                spaced(d, w / 2, h / 2 - px(20), "SELECT A MOD", tech_font(px(19)), rgb(BLUE_HI), px(5))
                d.rectangle((w // 2 - px(28), h // 2 + px(14), w // 2 + px(28), h // 2 + px(16)), fill=rgb(BORDER))
            framed = panel_frame(px, im, 1.0)
            # keep only the current size
            self.backgrounds = {key: (ImageTk.PhotoImage(framed, master=self), framed)}
        photo, self.picture = self.backgrounds[key]
        return photo

    def paint(self):
        self.job = None
        w, h = self.winfo_width(), self.winfo_height()
        if w < 50 or h < 50:
            return
        self.delete("all")
        app, S = self.app, self.app.art.px
        s = state.load()
        known = self.mid and (self.mid in s["installed"] or self.mid in app.remote)
        if not known:
            self.create_image(0, 0, anchor="nw", image=self._background(w, h, True))
            return
        data = info(s, app.remote, self.mid)
        column = min(w - S(80), S(760))
        left, cx = (w - column) // 2, w // 2
        side = max(S(96), min(S(240), int(h * 0.28)))
        y = S(40)
        self.create_image(cx, y, anchor="n", image=app.art.photo(app.icon_path(s, self.mid, data["manifest"]),
                                                                 side / app.scale, side / app.scale, radius=16))
        y += side + S(22)

        def centred(text, font, fill, gap):
            nonlocal y
            item = self.create_text(cx, y, anchor="n", text=text, font=font, fill=fill, width=column, justify="center")
            y = self.bbox(item)[3] + S(gap)
        centred(data["name"], app.f_hero, TEXT, 4)
        centred("v%s   ·   %s" % (data["version"], data["status"]), app.f_fact, data["status_colour"], 20)
        if data["description"]:
            centred(data["description"], app.f_lead, TEXT, 14)
        if data["details"]:
            centred(data["details"], app.f_fact, MUTED, 14)
        self.create_line(left + column // 4, y, left + column * 3 // 4, y, fill=BORDER)
        draw_facts(self, app, data["facts"], left + S(100), y + S(22), column - S(160), S(170), (app.f_key, app.f_fact))
        content = [self.bbox(item) for item in self.find_all()]           # the background steps back around these
        self.tag_lower(self.create_image(0, 0, anchor="nw",
                                         image=self._background(w, h, False, [b for b in content if b])))
        fade_history(self, self.picture, lambda m=self.mid: app.on_mod_history(m))
