"""A panel over the dimmed window: the base of the options, dependency and confirmation dialogs.

A subclass fills self.box (a canvas) in draw() and ends it with self.finish(width, height).
"""
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from .gui import BLUE, BORDER, MUTED, PANEL
from .popover import clip_window
from .setup_screen import dot_matrix, panel_frame, set_opacity

DIM_LEVEL = 0.68


class Modal:
    def __init__(self, app):
        self.app, self.images, self.closed = app, [], False
        below = app.S(app.title_height)                      # the title bar stays usable
        self.dim = tk.Canvas(app, bg="#000000", highlightthickness=0, bd=0)
        self.dim.place(x=0, y=below, relwidth=1, relheight=1, height=-below)
        tk.Misc.lift(self.dim)
        self.dim.update_idletasks()
        set_opacity(self.dim, DIM_LEVEL)
        self.dim.bind("<Button-1>", lambda e: self.close())
        self.box = tk.Canvas(app, bg=PANEL, highlightthickness=0, bd=0)
        self.draw()
        self.escape = app.bind("<Escape>", lambda e: self.close(), add="+")
        self.box.focus_set()

    def draw(self):
        raise NotImplementedError

    def picture(self, image):
        photo = ImageTk.PhotoImage(image, master=self.box)
        self.images.append(photo)
        return photo

    def finish(self, w, h):
        """Size the box, put the framed background behind what has been drawn, and centre it."""
        app, c = self.app, self.box
        c.configure(width=w, height=h)
        see_through = set(c.find_withtag("see-through"))       # the background stays as it is behind these
        content = [c.bbox(item) for item in c.find_all() if item not in see_through]
        framed = self.framed = panel_frame(app.art.px, dot_matrix(app.art.px, w, h, [b for b in content if b]), 1.0)
        c.tag_lower(c.create_image(0, 0, anchor="nw", image=self.picture(framed)))
        c.place(relx=0.5, rely=0.5, anchor="center")
        tk.Misc.lift(c)
        c.update_idletasks()
        rounded = Image.new("L", (w, h), 0)
        ImageDraw.Draw(rounded).rounded_rectangle((0, 0, w - 1, h - 1), app.art.px(10), fill=255)
        clip_window(c, rounded)

    def clickable(self, tag, command):
        self.box.tag_bind(tag, "<ButtonRelease-1>", lambda e: command())
        self.box.tag_bind(tag, "<Enter>", lambda e: self.box.configure(cursor="hand2"))
        self.box.tag_bind(tag, "<Leave>", lambda e: self.box.configure(cursor=""))

    def button(self, x, y, width, text, command, tag, primary=False, colour=None):
        """A 36 px high button with its top left corner at (x, y) pixels; `width` is logical."""
        app, c = self.app, self.box
        back = app.art.box(width, 36, 9, colour or BLUE) if primary else app.art.box(width, 36, 9, PANEL, BORDER)
        c.create_image(x, y, anchor="nw", image=back, tags=tag)
        c.create_text(x + app.S(width) // 2, y + app.S(18), text=text, font=app.f_head,
                      fill="#FFFFFF" if primary else MUTED, tags=tag)
        self.clickable(tag, command)

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.escape:
            # remove only our own Escape handler (Tk would otherwise drop every one bound to the window)
            script = self.app.bind("<Escape>")
            kept = "\n".join(line for line in script.split("\n") if self.escape not in line)
            self.app.bind("<Escape>", kept)
            self.app.deletecommand(self.escape)
        self.box.destroy()
        self.dim.destroy()
        self.app.modal = None
