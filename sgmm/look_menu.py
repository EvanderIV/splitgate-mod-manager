"""The sliders button at the top right of the header, and the small panel of appearance switches it opens."""
from . import look, popover
from .gui import BORDER, MUTED, PANEL, PANEL_HI, TEXT

BUTTON_W, BUTTON_H = 36, 32
RIGHT, TOP = 32, 16                    # the button's distance from the window's right edge and the header's top
WIDE, ROW, HEAD = 320, 50, 34
NAME = "Appearance"


class _Place:
    """Where a button drawn on a canvas is, in the words a Popover asks of a real widget."""

    def __init__(self, canvas, x, y, w, h):
        self.box = (canvas, x, y, w, h)

    def winfo_rootx(self):
        return self.box[0].winfo_rootx() + self.box[1]

    def winfo_rooty(self):
        return self.box[0].winfo_rooty() + self.box[2]

    def winfo_width(self):
        return self.box[3]

    def winfo_height(self):
        return self.box[4]


class LookMenu:
    def __init__(self, app, head):
        self.app, self.head, self.place, self.rows = app, head, None, {}
        # drawn once, then only moved and recoloured: an item put under the pointer reports the pointer entering it,
        # so redrawing the button from its own hover handler would never end
        self.backing = head.create_image(0, 0, anchor="nw", tags="look")
        self.icon = head.create_image(0, 0, tags="look", image=app.icon_buttons.glyph("sliders", 22))
        head.bind("<Configure>", lambda e: self.draw_button(e.width), add="+")
        head.tag_bind("look", "<Enter>", lambda e: self._hover(True))
        head.tag_bind("look", "<Leave>", lambda e: self._hover(False))
        head.tag_bind("look", "<ButtonRelease-1>", lambda e: self.toggle())

    # ------------------------------------------------------------ the button
    def draw_button(self, width):
        """Put the button at the right-hand end of a header `width` pixels wide."""
        app, S = self.app, self.app.art.px
        x, y, w, h = width - S(RIGHT) - S(BUTTON_W), S(TOP), S(BUTTON_W), S(BUTTON_H)
        if self.place and self.place.box[1] != x and self.is_open():
            app.filters.close_menu()                       # the button moves: the panel would be left behind
        self.place = _Place(self.head, x, y, w, h)
        self.head.coords(self.backing, x, y)
        self.head.coords(self.icon, x + w // 2, y + h // 2)
        self._fill(False)
        self.head.tag_raise("look")                       # above the banner, whichever was drawn first

    def _fill(self, hot):
        self.head.itemconfigure(self.backing, image=self.app.art.box(
            BUTTON_W, BUTTON_H, 9, PANEL_HI if hot else PANEL, BORDER))

    def _hover(self, on):
        app = self.app
        self._fill(on)
        self.head.configure(cursor="hand2" if on else "")
        if on and not self.is_open():
            x, y, w, h = self.place.box[1:]
            app.show_tip(self.head, x + w // 2, y + h, NAME)
        else:
            app.hide_tip()

    # ------------------------------------------------------------ the panel
    def is_open(self):
        return self.app.filters.menu_owner is self

    def toggle(self):
        if self.is_open():
            self.app.filters.close_menu()
        else:
            self.open()

    def open(self):
        app, S = self.app, self.app.art.px
        if app.modal or app.setup:
            return
        app.hide_tip()
        app.filters.close_menu()                           # one open panel at a time
        pop = popover.Popover(app, self.place, WIDE, HEAD + ROW * len(look.CHOICES) + 8)
        # it shares the filter bar's slot, which closes it on Escape or a click elsewhere
        app.filters.menu, app.filters.menu_owner = pop, self
        left, top = pop.origin
        pop.create_image(pop.tab[0] + S(popover.PAD) + S(BUTTON_W) // 2, pop.tab[1] + S(popover.PAD) + S(BUTTON_H) // 2,
                         image=app.icon_buttons.glyph("sliders", 22))
        pop.create_text(left + S(20), top + S(20), anchor="w", text="APPEARANCE", fill=MUTED, font=app.f_tiny)
        self.rows = {}
        for n, (key, label, note) in enumerate(look.CHOICES):
            y, tag = top + S(HEAD + ROW * n), "look-" + key
            # a panel-coloured backing makes the whole row clickable, not just its words
            pop.create_rectangle(left + S(6), y + S(2), left + S(WIDE - 6), y + S(ROW - 2), fill=PANEL, width=0,
                                 tags=tag)
            pop.create_text(left + S(20), y + S(16), anchor="w", text=label, fill=TEXT, font=app.f_head, tags=tag)
            pop.create_text(left + S(20), y + S(35), anchor="w", text=note, fill=MUTED, font=app.f_small, tags=tag)
            self.rows[key] = pop.create_image(left + S(WIDE - 20), y + S(ROW // 2), anchor="e",
                                              image=app.art.switch(app.look[key]), tags=tag)
            pop.tag_bind(tag, "<ButtonRelease-1>", lambda e, k=key: self.switch(k))
            pop.tag_bind(tag, "<Enter>", lambda e: pop.configure(cursor="hand2"))
            pop.tag_bind(tag, "<Leave>", lambda e: pop.configure(cursor=""))

        def in_tab(e):
            return pop.in_tab(e.x, e.y)
        pop.bind("<ButtonRelease-1>", lambda e: app.filters.close_menu() if in_tab(e) else None)
        pop.bind("<Motion>", lambda e: pop.configure(cursor="hand2") if in_tab(e) else None)

    def switch(self, key):
        app = self.app
        on = not app.look[key]
        look.save(key, on)
        app.look[key] = on
        if key == "smooth_scroll":                          # nothing to redraw but the switch itself
            app.filters.menu.itemconfigure(self.rows[key], image=app.art.switch(on))
        else:
            app.after_idle(app.restyle, True)              # not while the panel is still handling this click
