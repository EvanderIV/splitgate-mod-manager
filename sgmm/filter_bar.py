"""The controls above the mod list: view dropdown, search box, sort dropdown and sort direction."""
import tkinter as tk

from . import browse, popover
from .gui import BG, BLUE, BLUE_HI, BORDER, DIM, MUTED, PANEL, PANEL_HI, TEXT, Btn

HEIGHT = 32


class Dropdown(Btn):
    """A button showing the current choice; clicking it opens a list underneath."""

    def __init__(self, bar, choices, value, on_change, width):
        self.bar, self.choices, self.value, self.on_change = bar, choices, value, on_change
        super().__init__(bar, bar.app.art, "", lambda: bar.toggle_menu(self), "secondary", width, HEIGHT, bar.app.f_btn)
        art = self.art
        self.coords(self.txt, art.px(12), art.px(HEIGHT) // 2)
        self.itemconfigure(self.txt, anchor="w", text=dict(choices)[value])
        x, y, r = art.px(width - 16), art.px(HEIGHT) // 2, art.px(4)
        self.create_line(x - r, y - r // 2, x, y + r // 2, x + r, y - r // 2, fill=MUTED, width=art.px(2))

    def choose(self, value):
        self.bar.close_menu()
        if value != self.value:
            self.value = value
            self.itemconfigure(self.txt, text=dict(self.choices)[value])
            self.on_change(value)


def funnel(canvas, px, left=0, top=0, item=None):
    """Draw the filter symbol for a 36 x 32 button whose corner is at (left, top) pixels."""
    points = [(10, 9), (26, 9), (20, 17), (20, 24), (16, 22), (16, 17)]
    flat = [v for x, y in points for v in (left + px(x), top + px(y))]
    return canvas.create_polygon(*flat, fill="", outline=MUTED, width=max(1, px(1.5)))


class FilterButton(Btn):
    """A funnel; it turns blue while something is filtered out."""

    def __init__(self, bar):
        super().__init__(bar, bar.app.art, "", lambda: bar.toggle_filters(), "secondary", 36, HEIGHT, bar.app.f_btn)
        self.funnel = funnel(self, self.art.px)

    def mark(self, active):
        self.itemconfigure(self.funnel, fill=BLUE if active else "", outline=BLUE if active else MUTED)


class Check(tk.Canvas):
    """One tickable row of the filter list."""
    WIDTH = 172

    def __init__(self, master, app, label, note, on, on_toggle):
        self.app, self.on, self.on_toggle = app, on, on_toggle
        S = app.art.px
        self.h = 44 if note else 30
        super().__init__(master, width=S(self.WIDTH), height=S(self.h), bg=PANEL, highlightthickness=0, bd=0,
                         cursor="hand2")
        self.label, self.note = label, note
        self.bind("<Button-1>", lambda e: self.toggle())
        self.bind("<Enter>", lambda e: self.configure(bg=PANEL_HI) or self.paint())
        self.bind("<Leave>", lambda e: self.configure(bg=PANEL) or self.paint())
        self.paint()

    def toggle(self):
        self.on = not self.on
        self.paint()
        self.on_toggle(self.on)

    def paint(self):
        S = self.app.art.px
        self.delete("all")
        self.create_image(S(10), S(15), anchor="w", image=self.app.art.box(
            16, 16, 4, BLUE if self.on else self.cget("bg"), BLUE if self.on else BORDER, 1))
        if self.on:
            self.create_line(S(14), S(15), S(17), S(18), S(23), S(11), fill="#FFFFFF", width=S(2))
        self.create_text(S(34), S(15), anchor="w", text=self.label, fill=TEXT if self.on else MUTED,
                         font=self.app.f_btn)
        if self.note:
            self.create_text(S(34), S(32), anchor="w", text=self.note, fill=DIM, font=self.app.f_tiny)


class SearchBox(tk.Canvas):
    def __init__(self, bar, on_change):
        self.app, self.art = bar.app, bar.app.art
        super().__init__(bar, width=self.art.px(110), height=self.art.px(HEIGHT), bg=BG, highlightthickness=0, bd=0,
                         cursor="xterm")
        self.var = tk.StringVar(master=self)
        self.entry = tk.Entry(self, textvariable=self.var, bg=PANEL, fg=TEXT, insertbackground=TEXT, bd=0,
                              highlightthickness=0, font=self.app.f_body)
        self.hint = tk.Label(self, text="Search mods", bg=PANEL, fg=DIM, font=self.app.f_body, bd=0, cursor="xterm")
        self.focused, self.job, self.on_change = False, None, on_change
        self.bind("<Configure>", lambda e: self.paint())
        self.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.hint.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda e: self._focus(True))
        self.entry.bind("<FocusOut>", lambda e: self._focus(False))
        self.entry.bind("<Escape>", lambda e: self.var.set(""))
        self.var.trace_add("write", lambda *_: self._typed())

    def _focus(self, on):
        self.focused = on
        self.paint()

    def _typed(self):
        self.paint()
        if self.job:
            self.after_cancel(self.job)
        self.job = self.after(150, lambda: self.on_change(self.var.get()))         # wait for a pause in typing

    def paint(self):
        S = self.art.px
        w, h = max(self.winfo_width(), S(60)), S(HEIGHT)           # draw to the real width, however narrow
        self.hint.configure(text="Search mods" if w >= S(132) else "Search")
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self.art.box(
            w / self.app.scale, HEIGHT, 9, PANEL, BLUE if self.focused else BORDER, 1))
        cx, cy, r = S(17), h // 2 - S(2), S(5)                                    # the magnifying glass
        self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=MUTED, width=S(2))
        self.create_line(cx + S(4), cy + S(4), cx + S(9), cy + S(9), fill=MUTED, width=S(2), capstyle="round")
        clear = bool(self.var.get())
        self.create_window(S(34), h // 2, anchor="w", window=self.entry, width=w - S(34) - S(28 if clear else 10))
        if clear:
            x = self.create_text(w - S(15), h // 2, text="✕", fill=MUTED, font=self.app.f_small)
            self.tag_bind(x, "<Button-1>", lambda e: self.var.set(""))
        if self.var.get() or self.focused:
            self.hint.place_forget()
        else:
            self.hint.place(x=S(35), y=h // 2, anchor="w")
            self.hint.lift()


class FilterBar(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=BG)
        self.app, self.menu, self.menu_owner, self.tip = app, None, None, None
        S = app.art.px
        self.tab, self.query = "installed", ""
        self.order = {tab: (choices[0][0], False) for tab, choices in browse.SORTS.items()}   # each tab's own sort
        self.sort, self.reverse = self.order[self.tab]
        self.sides = {key for key, _label in browse.SIDES}                 # everything is allowed to begin with
        self.tags = {key for key, _label in browse.TAGS}
        self.checks = {}
        self.search = SearchBox(self, self.set_query)
        self.search.grid(row=0, column=1, padx=(0, S(8)))
        self.filter_button = FilterButton(self)
        self.filter_button.grid(row=0, column=2, padx=(0, S(8)))
        self.sort_box = Dropdown(self, browse.SORTS[self.tab], self.sort, self.set_sort, 120)
        self.sort_box.grid(row=0, column=3)
        self.arrow = Btn(self, app.art, "↓", self.flip, "secondary", 34, HEIGHT, app.f_head)
        self.arrow.grid(row=0, column=4, padx=(S(6), 0))
        self.arrow.bind("<Enter>", lambda e: self.show_tip(), add="+")
        self.arrow.bind("<Leave>", lambda e: self.hide_tip(), add="+")
        app.bind_all("<Button-1>", self._click_anywhere, add="+")
        app.bind_all("<Escape>", lambda e: self.close_menu(), add="+")

    def snapshot(self):
        """What the player has chosen, to carry over when the window rebuilds itself."""
        order = dict(self.order, **{self.tab: (self.sort, self.reverse)})
        return {"tab": self.tab, "query": self.query, "order": order, "sides": set(self.sides),
                "tags": set(self.tags)}

    def restore(self, kept):
        self.tab, self.query, self.order = kept["tab"], kept["query"], kept["order"]
        self.sides, self.tags = kept["sides"], kept["tags"]
        self.sort, self.reverse = self.order[self.tab]
        box = self.sort_box
        box.choices, box.value = browse.SORTS[self.tab], self.sort
        box.itemconfigure(box.txt, text=dict(box.choices)[self.sort])
        self.arrow.set_text("\u2191" if self.reverse else "\u2193")
        self.filter_button.mark(self.filtering())
        self.search.var.set(self.query)                  # the same text as self.query: the list isn't redrawn

    def size_search(self, width):
        """The search box takes what is left of `width` after the other controls, up to a fifth of the screen."""
        S = self.app.art.px
        others = (self.filter_button.winfo_reqwidth() + self.sort_box.winfo_reqwidth()
                  + self.arrow.winfo_reqwidth() + S(8) * 2 + S(6))
        wanted = max(S(60), min(width - others, self.winfo_screenwidth() // 5))
        if wanted != int(self.search.cget("width")):
            self.close_menu()                              # the buttons move: an open panel would be left behind
            self.search.configure(width=wanted)

    # ------------------------------------------------------------ choices
    def set_tab(self, tab):
        """Switch lists: the search text stays, the sort is the one last used on that tab."""
        self.close_menu()
        self.order[self.tab] = (self.sort, self.reverse)
        self.tab = tab
        self.sort, self.reverse = self.order[tab]
        box = self.sort_box
        box.choices, box.value = browse.SORTS[tab], self.sort
        box.itemconfigure(box.txt, text=dict(box.choices)[self.sort])
        self.arrow.set_text("\u2191" if self.reverse else "\u2193")

    def set_query(self, text):
        if text != self.query:
            self.query = text
            self.app.view_changed()

    def set_sort(self, value):
        self.sort, self.reverse = value, False                    # every sort starts in its natural direction
        self.arrow.set_text("↓")
        self.app.view_changed()

    def flip(self):
        self.reverse = not self.reverse
        self.arrow.set_text("↑" if self.reverse else "↓")
        if self.tip:
            self.show_tip()
        self.app.view_changed()

    # ------------------------------------------------------------ category filters
    def filtering(self):
        return len(self.sides) < len(browse.SIDES) or len(self.tags) < len(browse.TAGS)

    def allowed(self):
        """What to pass to browse.listing: None for a column with everything ticked."""
        return {"sides": self.sides if len(self.sides) < len(browse.SIDES) else None,
                "tags": self.tags if len(self.tags) < len(browse.TAGS) else None}

    def set_allowed(self, group, key, on):
        chosen = self.sides if group == "sides" else self.tags
        (chosen.add if on else chosen.discard)(key)
        self.filter_button.mark(self.filtering())
        if self.menu_owner is self.filter_button:
            self._mark_tab()
        self.app.view_changed()

    def reset_filters(self):
        for check in self.checks.values():
            if not check.on:
                check.toggle()

    def toggle_filters(self):
        was = self.menu_owner
        self.close_menu()
        if was is self.filter_button:
            return
        app, S = self.app, self.app.art.px
        pop = self.menu = popover.Popover(app, self.filter_button, 372, 190)
        left, top = pop.origin
        # the button, now the tab of the open panel: clicking it again closes
        tab_x, tab_y = pop.tab[0] + S(popover.PAD), pop.tab[1] + S(popover.PAD)
        self.tab_funnel = funnel(pop, S, tab_x, tab_y)
        self._mark_tab()
        pop.bind("<Button-1>", lambda e: self.close_menu() if pop.in_tab(e.x, e.y) else None)
        pop.bind("<Motion>", lambda e: pop.configure(cursor="hand2" if pop.in_tab(e.x, e.y) else ""))
        self.checks = {}
        for column, (group, title, choices, chosen) in enumerate((
                ("sides", "RUNS ON", browse.SIDES, self.sides), ("tags", "TAGS", browse.TAGS, self.tags))):
            x = left + S(10 + column * 186)
            pop.create_text(x + S(10), top + S(16), anchor="w", text=title, fill=DIM, font=app.f_tiny)
            y = top + S(28)
            for key, label in choices:
                check = Check(pop, app, label, browse.SIDE_NOTES.get(key), key in chosen,
                              lambda on, g=group, k=key: self.set_allowed(g, k, on))
                pop.create_window(x, y, anchor="nw", window=check)
                y += S(check.h)
                self.checks[key] = check
        pop.create_line(left + S(186), top + S(14), left + S(186), top + S(146), fill=BORDER)
        reset = pop.create_text(left + S(356), top + S(170), anchor="e", text="Show everything", fill=BLUE_HI,
                                font=app.f_small)
        pop.tag_bind(reset, "<Button-1>", lambda e: self.reset_filters())
        pop.tag_bind(reset, "<Enter>", lambda e: pop.configure(cursor="hand2"))
        pop.tag_bind(reset, "<Leave>", lambda e: pop.configure(cursor=""))
        self.menu_owner = self.filter_button

    def _mark_tab(self):
        active = self.filtering()
        self.menu.itemconfigure(self.tab_funnel, fill=BLUE if active else "", outline=BLUE if active else TEXT)

    # ------------------------------------------------------------ the dropdown list and the arrow's hint
    def _below(self, widget):
        return (widget.winfo_rootx() - self.app.winfo_rootx(),
                widget.winfo_rooty() - self.app.winfo_rooty() + widget.winfo_height() + self.app.art.px(4))

    def toggle_menu(self, owner):
        was = self.menu_owner
        self.close_menu()
        if was is owner:
            return
        S = self.app.art.px
        self.menu = tk.Frame(self.app, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, highlightcolor=BORDER)
        for value, label in owner.choices:
            row = tk.Label(self.menu, text=label, anchor="w", bg=PANEL, fg=BLUE if value == owner.value else TEXT,
                           font=self.app.f_btn, padx=S(12), pady=S(6), cursor="hand2")
            row.pack(fill="x")
            row.bind("<Enter>", lambda e, r=row: r.configure(bg=PANEL_HI))
            row.bind("<Leave>", lambda e, r=row: r.configure(bg=PANEL))
            row.bind("<ButtonRelease-1>", lambda e, v=value: owner.choose(v))
        x, y = self._below(owner)
        self.menu.place(x=x, y=y, width=owner.winfo_width())
        self.menu.lift()
        self.menu_owner = owner

    def close_menu(self):
        if self.menu:
            self.menu.destroy()
        self.menu, self.menu_owner = None, None

    def _click_anywhere(self, event):
        search = self.search
        if search.focused and event.widget not in (search, search.entry, search.hint):
            self.app.focus_set()                                    # a click anywhere else leaves the search box
        if self.menu and event.widget is not self.menu_owner and not str(event.widget).startswith(str(self.menu)):
            self.close_menu()

    def show_tip(self):
        self.hide_tip()
        self.tip = tk.Label(self.app, text=browse.DIRECTIONS[self.sort][int(self.reverse)], bg=PANEL_HI, fg=TEXT,
                            font=self.app.f_small, padx=8, pady=3, highlightthickness=1, highlightbackground=BORDER)
        x, y = self._below(self.arrow)
        self.tip.place(x=x + self.arrow.winfo_width(), y=y, anchor="ne")
        self.tip.lift()

    def hide_tip(self):
        if self.tip:
            self.tip.destroy()
            self.tip = None
