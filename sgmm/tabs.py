"""The Installed / Store tabs above the mod list, and what the list shows when it has nothing to list."""
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from .gui import BG, BLUE, BORDER, DIM, MUTED, TEXT, YELLOW, Btn, rgb
from .setup_screen import body_font

TABS = (("installed", "INSTALLED"), ("store", "STORE"))
HEIGHT = 36


def count_badge(scale, text, active):
    """A count in a pill, as one picture. Tk centres text by its line box, which leaves digits looking high or
    low; here the digits themselves are centred."""
    k = 4                                                    # supersampled
    font = body_font(int(round(11 * scale * k)))
    left, top, right, bottom = font.getbbox(text)            # the ink, not the line
    h = int(round(18 * scale))
    w = max(int(round(22 * scale)), int(round((right - left) / k + 12 * scale)))
    im = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), h * k // 2, fill=rgb(BLUE if active else "#1B2748") + (255,))
    d.text(((w * k - (right - left)) / 2 - left, (h * k - (bottom - top)) / 2 - top), text, font=font,
           fill=rgb("#FFFFFF" if active else MUTED) + (255,))
    return im.resize((w, h), Image.LANCZOS)


class TabBar(tk.Canvas):
    """Two tabs with a count each. A yellow dot marks Installed while any of its mods has an update."""

    def __init__(self, master, app):
        super().__init__(master, height=app.art.px(HEIGHT), width=1, bg=BG, highlightthickness=0, bd=0)
        self.app, self.active, self.counts, self.updates, self.hover = app, "installed", {}, False, None
        self.spans, self.badges = {}, {}                      # tab -> (x0, x1) pixels; cached count pictures
        self.bind("<Configure>", lambda e: self.paint())
        self.bind("<Motion>", lambda e: self._hover(self._tab_at(e.x)))
        self.bind("<Leave>", lambda e: self._hover(None))
        self.bind("<ButtonRelease-1>", self._click)

    def set(self, active, counts, updates):
        self.active, self.counts, self.updates = active, counts, updates
        self.paint()

    def _tab_at(self, x):
        return next((tab for tab, (x0, x1) in self.spans.items() if x0 <= x < x1), None)

    def _hover(self, tab):
        if tab != self.hover:
            self.hover = tab
            self.configure(cursor="hand2" if tab else "")
            self.paint()

    def _click(self, event):
        tab = self._tab_at(event.x)
        if tab:
            self.app.show_tab(tab)

    def paint(self):
        app, S = self.app, self.app.art.px
        self.delete("all")
        width, base = max(self.winfo_width(), S(300)), S(HEIGHT) - S(2)
        self.create_line(0, base, width, base, fill=BORDER, width=S(1))
        x = 0
        for tab, label in TABS:
            on = tab == self.active
            colour = TEXT if on or tab == self.hover else MUTED
            text = self.create_text(x + S(12), S(16), anchor="w", text=label, font=app.f_head, fill=colour)
            end = self.bbox(text)[2]
            if tab in self.counts:
                key = (str(self.counts[tab]), on)
                if key not in self.badges:
                    self.badges[key] = ImageTk.PhotoImage(count_badge(app.scale, *key), master=self)
                self.create_image(end + S(8), S(16), anchor="w", image=self.badges[key], tags="badge")
                end += S(8) + self.badges[key].width()
            if tab == "installed" and self.updates:
                self.create_oval(end + S(5), S(7), end + S(13), S(15), fill=YELLOW, width=0, tags="update-dot")
                end += S(13)
            end += S(12)
            if on:
                self.create_rectangle(x, base - S(2), end, base + S(1), fill=BLUE, width=0, tags="underline")
            self.spans[tab] = (x, end)
            x = end + S(8)


def message(app, parent, title, detail="", button=None, command=None):
    """A centred note in the mod list, with an optional button."""
    S = app.S
    box = tk.Frame(parent, bg=BG)
    box.pack(fill="x", pady=(S(48), S(16)))
    tk.Label(box, text=title, bg=BG, fg=TEXT, font=app.f_title).pack()
    if detail:
        tk.Label(box, text=detail, bg=BG, fg=DIM, font=app.f_body, justify="center").pack(pady=(S(6), 0))
    made = None
    if button:
        wide = max(150, int(app.f_head.measure(button) / app.scale) + 48)
        made = Btn(box, app.art, button, command, "primary", wide, 40, app.f_head)
        made.pack(pady=(S(18), 0))
    return made


def empty_list(app, s):
    """Explain why the current tab lists nothing, and offer the way forward. Returns the button, if any."""
    from . import browse
    f, parent = app.filters, app.inner
    query = f.query.strip()
    if f.tab == "installed" and not s["installed"]:
        return message(app, parent, "No mods installed yet", "Pick something out in the Store.", "Go to Store",
                       lambda: app.show_tab("store"))
    if f.tab == "store" and not app.remote:
        if app.catalog_state == "loading":
            return message(app, parent, "Loading the Store…")
        if app.catalog_state == "failed":
            return message(app, parent, "Can't reach the Store", "Check your connection, then try again.",
                           "Try again", lambda: app.refresh_catalog())
        return message(app, parent, "The Store is empty", "Nothing has been published to your catalogs yet.")
    other = "store" if f.tab == "installed" else "installed"
    title = "No mods match “%s”" % query if query else "No mods match these filters"
    detail = "Some may be hidden by your filters." if query and f.filtering() else ""
    found = len(browse.listing(s, app.remote, other, f.query, **f.allowed())) if query else 0
    if not found:
        return message(app, parent, title, detail)
    where = dict(TABS)[other].title()
    return message(app, parent, title, detail, "%d result%s in %s →" % (found, "" if found == 1 else "s", where),
                   lambda: app.show_tab(other))
