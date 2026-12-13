"""A mod's options, shown as a panel over the dimmed window (the same in narrow and fullscreen layouts).

Everything is drawn on one canvas: sliders for ranged numbers, a switch for yes/no, pills for choices, and a text box
for anything else. Nothing is saved until Save.
"""
import tkinter as tk

from PIL import Image, ImageDraw

from . import state
from .gui import BG, BLUE, BLUE_HI, BORDER, MUTED, PANEL_HI, RED, TEXT, rgb
from .modal import Modal

WIDTH, SIDE = 560, 40                              # logical pixels: panel width, inner margin


def is_slider(spec):
    return spec.get("type") in ("int", "float") and "min" in spec and "max" in spec


def step_of(spec):
    return spec.get("step") or (1 if spec.get("type") == "int" else 0.05)


def snap(spec, value):
    """The nearest allowed value of a slider."""
    low, high, step = spec["min"], spec["max"], step_of(spec)
    value = min(high, max(low, low + round((value - low) / step) * step))
    return int(round(value)) if spec.get("type") == "int" else round(value, 4)


def show(spec, value):
    if spec.get("type") == "float":
        return "%.2f%s" % (float(value), spec.get("unit", ""))
    return "%s%s" % (value, spec.get("unit", ""))


class OptionsDialog(Modal):
    def __init__(self, app, mid, on_save):
        """on_save({key: value}) is called when Save is pressed and something differs."""
        self.mid, self.on_save = mid, on_save
        s = state.load()
        self.specs = state.manifest(s, mid).get("options", {})
        self.before = state.option_values(s, mid)
        self.values = {k: self.before[k] for k in self.specs}
        self.title = s["installed"][mid].get("name", mid)
        self.entries = {}
        super().__init__(app)

    # ------------------------------------------------------------ drawing
    def draw(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("all")
        w, left, right = S(WIDTH), S(SIDE), S(WIDTH - SIDE)
        c.create_text(w // 2, S(34), text=self.title, font=app.f_hero, fill=TEXT, tags="title")
        c.create_text(w // 2, S(66), text="O P T I O N S", font=app.f_key, fill=BLUE_HI)
        y = S(100)
        for key, spec in self.specs.items():
            c.create_text(left, y, anchor="nw", text=spec.get("label", key), font=app.f_head, fill=TEXT)
            y += S(26)
            if spec.get("help"):
                item = c.create_text(left, y, anchor="nw", text=spec["help"], font=app.f_small, fill=MUTED,
                                     width=right - left)
                y = c.bbox(item)[3] + S(8)
            y = self._control(key, spec, left, right, y) + S(22)
        self.problem = c.create_text(w // 2, y, anchor="n", text="", font=app.f_small, fill=RED, width=right - left)
        y += S(30)
        self.button(right - S(130), y, 130, "Save", self.save, "save", primary=True)
        self.button(right - S(246), y, 104, "Cancel", self.close, "cancel")
        c.create_text(left, y + S(18), anchor="w", text="Reset to defaults", font=app.f_small, fill=BLUE_HI, tags="reset")
        self.clickable("reset", self.reset)
        self.finish(w, y + S(36) + S(24))

    def _control(self, key, spec, left, right, y):
        """Draw the control for one option below y; returns its bottom."""
        app, S, c = self.app, self.app.S, self.box
        tag = "opt-" + key
        if is_slider(spec):
            track0, track1, cy = left + S(10), right - S(96), y + S(14)

            def paint():
                c.delete(tag)
                value = self.values[key]
                share = (value - spec["min"]) / float(spec["max"] - spec["min"])
                x = track0 + (track1 - track0) * share
                c.create_line(track0, cy, track1, cy, width=S(6), capstyle="round", fill="#24325C", tags=tag)
                if share > 0:
                    c.create_line(track0, cy, x, cy, width=S(6), capstyle="round", fill=BLUE, tags=tag)
                default = spec.get("default")
                if default is not None:                      # a notch marking the default
                    dx = track0 + (track1 - track0) * (default - spec["min"]) / float(spec["max"] - spec["min"])
                    c.create_line(dx, cy + S(9), dx, cy + S(14), width=S(2), fill=MUTED, tags=tag)
                knob = self._knob()
                c.create_image(x, cy, image=knob, tags=tag)
                c.create_text(right, cy, anchor="e", text=show(spec, value), font=app.f_head, fill=TEXT, tags=tag)
                c.create_rectangle(track0 - S(10), cy - S(14), track1 + S(10), cy + S(14), fill="", outline="",
                                   tags=(tag, tag + "-hit"))

            def drag(event):
                share = (event.x - track0) / float(track1 - track0)
                new = snap(spec, spec["min"] + share * (spec["max"] - spec["min"]))
                if new != self.values[key]:
                    self.values[key] = new
                    paint()

            def over(event):
                inside = track0 - S(10) <= event.x <= track1 + S(10) and abs(event.y - cy) <= S(14)
                if inside:
                    self.dragging = (drag, key)
                    drag(event)
            c.bind("<ButtonPress-1>", over, add="+")
            c.bind("<B1-Motion>", lambda e: self.dragging and self.dragging[1] == key and drag(e), add="+")
            c.bind("<ButtonRelease-1>", lambda e: setattr(self, "dragging", None), add="+")
            self.dragging = None
            paint()
            return y + S(30)
        if spec.get("type") == "bool":
            def paint():
                c.delete(tag)
                on = bool(self.values[key])
                c.create_image(left, y, anchor="nw", image=app.art.switch(on), tags=tag)
                c.create_text(left + S(58), y + S(12), anchor="w", text="On" if on else "Off", font=app.f_body,
                              fill=TEXT, tags=tag)

            def flip():
                self.values[key] = not self.values[key]
                paint()
            paint()
            self.clickable(tag, flip)
            return y + S(26)
        if spec.get("type") == "choice":
            def paint():
                c.delete(tag)
                x = left
                for n, choice in enumerate(spec["choices"]):
                    width = app.f_btn.measure(str(choice)) / app.scale + 28
                    chosen = str(self.values[key]) == str(choice)
                    one = "%s-%d" % (tag, n)
                    c.create_image(x, y, anchor="nw", image=app.art.box(width, 30, 9, BLUE if chosen else PANEL_HI),
                                   tags=(tag, one))
                    c.create_text(x + S(width) // 2, y + S(15), text=str(choice), font=app.f_btn,
                                  fill="#FFFFFF" if chosen else MUTED, tags=(tag, one))
                    self.clickable(one, lambda v=choice: (self.values.__setitem__(key, v), paint()))
                    x += S(width + 6)
            paint()
            return y + S(30)
        var = tk.StringVar(master=c, value=str(self.values[key]))
        entry = tk.Entry(c, textvariable=var, bg=BG, fg=TEXT, insertbackground=TEXT, bd=0, highlightthickness=1,
                         highlightbackground=BORDER, highlightcolor=BLUE, font=app.f_body)
        c.create_window(left, y, anchor="nw", window=entry, width=right - left, height=S(28))
        self.entries[key] = var
        return y + S(28)

    def _knob(self):
        if not hasattr(self, "knob"):
            side, k = self.app.S(20), 4
            im = Image.new("RGBA", (side * k, side * k), (0, 0, 0, 0))
            ImageDraw.Draw(im).ellipse((k, k, side * k - k, side * k - k), fill=(255, 255, 255, 255),
                                       outline=rgb(BLUE) + (255,), width=3 * k)
            self.knob = self.picture(im.resize((side, side), Image.LANCZOS))
        return self.knob

    # ------------------------------------------------------------ actions
    def reset(self):
        for key, spec in self.specs.items():
            self.values[key] = spec.get("default")
        self.entries = {}
        for sequence in ("<ButtonPress-1>", "<B1-Motion>", "<ButtonRelease-1>"):
            self.box.unbind(sequence)
        self.images = []
        self.__dict__.pop("knob", None)
        self.draw()

    def save(self):
        from . import cli
        changed = {}
        try:
            for key, spec in self.specs.items():
                raw = self.entries[key].get() if key in self.entries else self.values[key]
                value = cli.parse_value(spec, str(raw))          # same rules as the command line
                if value != self.before.get(key):
                    changed[key] = value
        except (ValueError, TypeError) as e:
            self.box.itemconfigure(self.problem, text="%s: %s" % (spec.get("label", key), e))
            return
        self.close()
        if changed:
            self.on_save(changed)
