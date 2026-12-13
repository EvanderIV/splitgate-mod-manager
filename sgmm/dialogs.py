"""The popups that list mods ("install what it needs?", "remove or disable what needs it?", "remove or delete
everything?") and the version and history windows."""
import tkinter as tk

from PIL import Image

from . import scrolling
from .details import format_size
from .setup_screen import PANEL_FILL
from .gui import BG, BLUE, BLUE_HI, BORDER, MUTED, PANEL, RED, TEXT, asset, bind_wheel
from .modal import Modal

WIDTH, SIDE, ROW, VISIBLE = 580, 36, 62, 5          # logical pixels; rows shown before the list scrolls
DANGER = "#C8283C"


INSTALL = {"title": "Required Mods", "yes": "Install All", "colour": BLUE,
           "message": "This mod has required dependencies to function. Would you like to install all?"}
REMOVE = {"title": "Remove Mods", "yes": "Remove All", "colour": DANGER,
          "message": "This mod is a dependency. Do you want to remove all these mods?"}
DISABLE = {"title": "Disable Mods", "yes": "Disable All", "colour": BLUE,
           "message": "This mod is a dependency. Do you want to disable all these mods?"}
REMOVE_ONE = {"title": "Remove Mod", "yes": "Remove", "colour": DANGER, "message": "Do you want to remove this mod?"}
REMOVE_ALL = {"title": "Remove All Mods", "yes": "Remove From Game", "colour": BLUE,
              "message": "Take every mod out of Splitgate? Removing keeps them in the manager. Deleting also erases "
                         "them from this computer."}
DELETE_ALL = {"title": "Delete All Mods", "yes": "Delete All", "colour": DANGER,
              "message": "Delete every mod, its downloads and the files built from them from this computer? This "
                         "can\u2019t be undone."}


class ModListDialog(Modal):
    VISIBLE = VISIBLE

    def __init__(self, app, wording, subject, rows, total, on_confirm, problems=()):
        """wording: one of the above. rows: [{"id", "name", "version", "size" (bytes), "icon" (path), and
        optionally "note" (shown after the version)}] listed.
        subject: a line of text under the title, or the row of the one mod being acted on.
        total: bytes of everything the button acts on (the listed mods and the one asked for), or None where size
        means nothing (disabling frees no space).
        problems: [(name, why)] that block it."""
        self.wording, self.subject, self.rows, self.total = wording, subject, rows, total
        self.problems, self.on_confirm, self.first = list(problems), on_confirm, 0
        if isinstance(subject, dict):
            self.VISIBLE = VISIBLE - 1                      # its card takes a row's room
        super().__init__(app)
        bind_wheel(self.box, self._wheel)

    def draw(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("all")
        w, left, right = S(WIDTH), S(SIDE), S(WIDTH - SIDE)
        c.create_text(w // 2, S(34), text=self.wording["title"], font=app.f_hero, fill=TEXT)
        if isinstance(self.subject, dict):                  # the mod being acted on, outlined to set it apart
            self._card(self.subject, S(66), WIDTH - 2 * SIDE, BLUE, "subject")
            below = S(66 + ROW + 4)
        else:
            c.create_text(w // 2, S(64), text=self.subject, font=app.f_key, fill=BLUE_HI, width=right - left)
            below = S(86)
        message = c.create_text(w // 2, below, anchor="n", font=app.f_lead, fill=TEXT, width=right - left,
                                justify="center", text=self.wording["message"])
        self.list_top = c.bbox(message)[3] + S(18 if self.rows else 0)
        shown = min(self.VISIBLE, len(self.rows))
        y = self.list_top + shown * S(ROW)
        self._rows()
        if len(self.rows) > self.VISIBLE:
            c.create_text(w // 2, y + S(4), anchor="n", font=app.f_small, fill=MUTED,
                          text="%d mods – scroll to see them all" % len(self.rows))
            y += S(24)
        for name, why in self.problems:
            item = c.create_text(left, y + S(6), anchor="nw", font=app.f_body, fill=RED, width=right - left,
                                 text="Can't install %s: %s." % (name, why))
            y = c.bbox(item)[3]
        self.finish(w, self._footer(y + S(22)) + S(24))

    def _footer(self, y):
        """Draw the buttons (and total) from height y down. Returns where they end."""
        app, S, c = self.app, self.app.S, self.box
        left, right = S(SIDE), S(WIDTH - SIDE)
        self.button(left, y, 104, "Cancel", self.close, "cancel")
        if not self.problems:
            self.button(right - S(132), y, 132, self.wording["yes"], self.confirm, "yes", primary=True,
                        colour=self.wording["colour"])
            end = right - S(148)
        else:
            end = right
        if self.total is not None:
            c.create_text(end, y + S(18), anchor="e", text="Total size: %s" % format_size(self.total),
                          font=app.f_head, fill=TEXT, tags="total")
        return y + S(36)

    def _card(self, row, y, wide, outline, tag):
        """One mod as a small card with picture, name, version and size; `wide` is logical, y in pixels."""
        app, S, c = self.app, self.app.S, self.box
        left = S(SIDE)
        c.create_image(left, y, anchor="nw", image=app.art.box(wide, ROW - 8, 10, PANEL, outline), tags=tag)
        c.create_image(left + S(8), y + S(7), anchor="nw",
                       image=app.art.photo(row["icon"] or asset("t_portal.jpg"), 40, 40, radius=8), tags=tag)
        c.create_text(left + S(60), y + S(18), anchor="w", text=row["name"][:44], font=app.f_head, fill=TEXT,
                      tags=(tag, "name"))
        version = "v%s" % row["version"] + (" · %s" % row["note"] if row.get("note") else "")
        c.create_text(left + S(60), y + S(38), anchor="w", text=version, font=app.f_small, fill=MUTED, tags=tag)
        c.create_text(left + S(wide - 14), y + S(27), anchor="e", text=format_size(row["size"]), font=app.f_head,
                      fill=MUTED, tags=tag)

    def _rows(self):
        """The visible slice of the list."""
        app, S, c = self.app, self.app.S, self.box
        c.delete("row")
        left, right = S(SIDE), S(WIDTH - SIDE)
        wide = WIDTH - 2 * SIDE - (14 if len(self.rows) > self.VISIBLE else 0)
        for n, row in enumerate(self.rows[self.first:self.first + self.VISIBLE]):
            self._card(row, self.list_top + n * S(ROW), wide, BORDER, "row")
        if len(self.rows) > self.VISIBLE:                          # scroll bar
            height = self.VISIBLE * S(ROW) - S(8)
            start = height * self.first / len(self.rows)
            c.create_line(right - S(3), self.list_top, right - S(3), self.list_top + height, width=S(5),
                          capstyle="round", fill=BG, tags="row")
            c.create_line(right - S(3), self.list_top + start, right - S(3),
                          self.list_top + start + height * self.VISIBLE / len(self.rows), width=S(5), capstyle="round",
                          fill=BLUE, tags="row")

    def _wheel(self, event):
        first = min(max(0, self.first - (1 if event.delta > 0 else -1)), max(0, len(self.rows) - self.VISIBLE))
        if first != self.first:
            self.first = first
            self._rows()
        return "break"                                        # don't scroll the mod list behind

    def confirm(self):
        self.close()
        self.on_confirm()


class RemoveAllDialog(ModListDialog):
    """"Remove all mods": the choice between taking them out of the game and also deleting them, with the extras."""
    VISIBLE = 3                          # the switches below need the room, down to the smallest window

    def __init__(self, app, rows, total, offer_launcher, on_remove, on_delete):
        """on_remove / on_delete are called with {"exe": bool, "launcher": bool}: the extras switched on."""
        self.extras = [("exe", "Restore the original game exe", "Undoes the patch. Leave off to use mods again.")]
        if offer_launcher:
            self.extras.append(("launcher", "Remove the Steam launcher",
                                "First clear Splitgate\u2019s Launch Options in Steam, or the game won\u2019t start."))
        self.chosen = {"exe": False, "launcher": False}
        self.on_delete = on_delete
        super().__init__(app, REMOVE_ALL, "%d installed" % len(rows), rows, total,
                         lambda: on_remove(dict(self.chosen)))

    def _footer(self, y):
        app, S, c = self.app, self.app.S, self.box
        left, right = S(SIDE), S(WIDTH - SIDE)
        for key, title, note in self.extras:
            tag = "extra_" + key
            c.create_text(left, y + S(4), anchor="w", text=title, font=app.f_head, fill=TEXT, tags=tag)
            c.create_text(left, y + S(24), anchor="w", text=note, font=app.f_small, fill=MUTED, tags=tag)
            c.create_image(right, y + S(14), anchor="e", image=app.art.switch(self.chosen[key]),
                           tags=(tag, tag + "_switch"))
            self.clickable(tag, lambda k=key: self.flip(k))
            y += S(48)
        y += S(12)
        self.button(left, y, 104, "Cancel", self.close, "cancel")
        self.button(right - S(170), y, 170, self.wording["yes"], self.confirm, "yes", primary=True,
                    colour=self.wording["colour"])
        self.button(right - S(170 + 12 + 150), y, 150, "Delete From Disk", self.delete, "delete", primary=True,
                    colour=DANGER)
        return y + S(36)

    def flip(self, key):
        self.chosen[key] = not self.chosen[key]
        self.box.itemconfigure("extra_%s_switch" % key, image=self.app.art.switch(self.chosen[key]))

    def delete(self):
        self.close()
        self.on_delete(dict(self.chosen))


class LicencesDialog(Modal):
    """Credits and licences, and the source code of the part whose licence (GPL) says it must come along."""
    WIDE = 520

    def __init__(self, app, on_notices, on_source):
        self.on_notices, self.on_source = on_notices, on_source
        super().__init__(app)

    def draw(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("all")
        w, left, right = S(self.WIDE), S(SIDE), S(self.WIDE - SIDE)
        c.create_text(w // 2, S(34), text="Licences", font=app.f_hero, fill=TEXT)
        message = c.create_text(w // 2, S(66), anchor="n", font=app.f_body, fill=TEXT, justify="center",
                                width=right - left,
                                text="The Mod Manager is MIT licensed. Its notices credit everything it includes. The "
                                     "built-in Oodle decoder is GPL licensed, and its source code comes with this "
                                     "program.")
        y = c.bbox(message)[3] + S(22)
        self.button(left, y, 90, "Close", self.close, "close")
        self.button(right - S(130), y, 130, "Open Notices", lambda: self.pick(self.on_notices), "notices",
                    primary=True)
        self.button(right - S(130 + 12 + 170), y, 170, "Save Source Code", lambda: self.pick(self.on_source),
                    "source")
        self.finish(w, y + S(36) + S(24))

    def pick(self, action):
        self.close()
        action()


class HistoryDialog(Modal):
    """What was installed and when, newest first (history.timeline())."""
    WIDE, ROWS, HIGH = 660, 5, 66                    # logical: width, rows on screen, row height

    def __init__(self, app, events):
        self.events, self.first = events, 0
        super().__init__(app)
        bind_wheel(self.box, self._wheel)

    def draw(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("all")
        w, left, right = S(self.WIDE), S(SIDE), S(self.WIDE - SIDE)
        c.create_text(w // 2, S(34), text="Version History", font=app.f_hero, fill=TEXT)
        c.create_text(w // 2, S(68), text="Kept on this computer only", font=app.f_small, fill=MUTED)
        self.list_top = S(92)
        if self.events:
            self._rows()
            y = self.list_top + min(self.ROWS, len(self.events)) * S(self.HIGH)
        else:
            c.create_text(w // 2, self.list_top + S(24), text="Nothing recorded yet.", font=app.f_lead, fill=TEXT)
            y = self.list_top + S(60)
        if len(self.events) > self.ROWS:
            c.create_text(left, y + S(30), anchor="w", font=app.f_small, fill=MUTED,
                          text="%d entries \u2013 scroll for older ones" % len(self.events))
        y += S(12)
        self.button(right - S(110), y, 110, "Close", self.close, "close", primary=True)
        self.finish(w, y + S(36) + S(24))

    def _rows(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("row")
        left, right = S(SIDE), S(self.WIDE - SIDE)
        scrolls = len(self.events) > self.ROWS
        wide = self.WIDE - 2 * SIDE - (14 if scrolls else 0)
        end = left + S(wide - 14)
        for n, e in enumerate(self.events[self.first:self.first + self.ROWS]):
            y = self.list_top + n * S(self.HIGH)
            c.create_image(left, y, anchor="nw", image=app.art.box(wide, self.HIGH - 8, 10, PANEL, BORDER), tags="row")
            when = c.create_text(end, y + S(19), anchor="e", text=e["time"], font=app.f_small, fill=MUTED, tags="row")
            head = c.create_text(end - (end - c.bbox(when)[0]) - S(16), y + S(19), anchor="e", text=e["headline"],
                                 font=app.f_head, fill=RED if e["action"] == "removed" else BLUE_HI, tags="row")
            name, room = e["name"], c.bbox(head)[0] - left - S(28)
            while len(name) > 4 and app.f_head.measure(name) > room:
                name = name[:-2].rstrip("\u2026 ") + "\u2026"
            c.create_text(left + S(14), y + S(19), anchor="w", text=name, font=app.f_head, fill=TEXT, tags="row")
            c.create_text(left + S(14), y + S(41), anchor="w", text=e["detail"], font=app.f_body, fill=TEXT, tags="row")
        if scrolls:
            height = self.ROWS * S(self.HIGH) - S(8)
            start = height * self.first / len(self.events)
            c.create_line(right - S(3), self.list_top, right - S(3), self.list_top + height, width=S(5),
                          capstyle="round", fill=BG, tags="row")
            c.create_line(right - S(3), self.list_top + start, right - S(3),
                          self.list_top + start + height * self.ROWS / len(self.events), width=S(5), capstyle="round",
                          fill=BLUE, tags="row")

    def _wheel(self, event):
        first = min(max(0, self.first - (1 if event.delta > 0 else -1)), max(0, len(self.events) - self.ROWS))
        if first != self.first:
            self.first = first
            self._rows()
        return "break"


class ModHistoryDialog(Modal):
    """Everything that happened to one mod, newest first, with each version's change notes. Scrolls smoothly."""
    WIDE, HIGH, NOTES = 620, 360, 12                  # logical width and tallest list; notes shown per entry
    FADE = 34                                         # logical depth of the fade where the list carries on

    def __init__(self, app, name, events):
        """events: history entries, newest first, each with "headline" and "notes" [(version, message)]."""
        self.name, self.events = name, events
        super().__init__(app)
        for widget in (self.box, self.view):
            bind_wheel(widget, self._wheel)

    def draw(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("all")
        w, left, right = S(self.WIDE), S(SIDE), S(self.WIDE - SIDE)
        c.create_text(w // 2, S(34), text="Version History", font=app.f_hero, fill=TEXT)
        c.create_text(w // 2, S(66), text=self.name, font=app.f_key, fill=BLUE_HI, width=right - left)
        top, wide = S(88), right - left - S(14)
        self.scroller, self.backdrop = None, None
        self.view = view = tk.Canvas(c, width=wide, height=1, bg=PANEL_FILL, highlightthickness=0, bd=0,
                                     yscrollincrement=1)
        y = 0
        for e in self.events:
            y = self._entry(view, e, y, wide) + S(8)
        if not self.events:
            view.create_text(wide // 2, S(20), text="Nothing recorded yet.", font=app.f_lead, fill=TEXT)
            y = S(48)
        self.total = max(1, y - S(8) if self.events else y)
        # at most HIGH, and never taller than the window leaves room for
        self.shown = max(S(120), min(self.total, S(self.HIGH), app.winfo_height() - S(250)))
        view.configure(height=self.shown, scrollregion=(0, 0, wide, max(self.total, self.shown)))
        c.create_window(left, top, anchor="nw", window=view, tags="see-through")
        self.top = top
        y = top + self.shown + S(20)
        self.button(right - S(110), y, 110, "Close", self.close, "close", primary=True)
        self.finish(w, y + S(36) + S(24))
        self._blend(left, top, wide)
        self._bar()

    def _blend(self, left, top, wide):
        """A Tk widget is a solid rectangle. This one shows the very piece of the popup's background that it covers,
        so only its cards are seen; where there is more to scroll to, they fade into that background."""
        view, depth = self.view, self.app.S(self.FADE)
        piece = self.framed.crop((left, top, left + wide, top + self.shown))
        self.backdrop = view.create_image(0, 0, anchor="nw", image=self.picture(piece), tags="backdrop")
        view.tag_lower(self.backdrop)
        ramp = Image.new("L", (1, depth))                      # clear at the top, solid at the bottom
        ramp.putdata([int(round(255 * (y / (depth - 1.0)) ** 0.8)) for y in range(depth)])
        ramp = ramp.resize((wide, depth))
        self.fades = []
        for from_y, alpha in ((0, ramp.transpose(Image.FLIP_TOP_BOTTOM)), (self.shown - depth, ramp)):
            strip = piece.crop((0, from_y, wide, from_y + depth)).convert("RGBA")
            strip.putalpha(alpha)
            self.fades.append((from_y, view.create_image(0, from_y, anchor="nw", image=self.picture(strip),
                                                         tags="fade")))

    def _pin(self):
        """Keep the background and the fades still while the cards scroll."""
        if not self.backdrop:
            return
        view, at = self.view, self.view.canvasy(0)
        view.coords(self.backdrop, 0, at)
        more = (at > 0, at + self.shown < self.total)                 # above, below
        for (from_y, item), wanted in zip(self.fades, more):
            view.coords(item, 0, at + from_y)
            view.itemconfigure(item, state="normal" if wanted else "hidden")

    def _entry(self, view, e, y, wide):
        app, S = self.app, self.app.S
        head = view.create_text(S(14), y + S(10), anchor="nw", text=e["headline"], font=app.f_head,
                                fill=RED if e["action"] == "removed" else BLUE_HI, tags="head")
        view.create_text(wide - S(14), y + S(11), anchor="ne", text=e.get("time", ""), font=app.f_small, fill=MUTED)
        bottom = view.bbox(head)[3]
        lines = ["%s   %s" % (v, m) for v, m in e["notes"][:self.NOTES]]
        if len(e["notes"]) > self.NOTES:
            lines.append("and %d more" % (len(e["notes"]) - self.NOTES))
        if lines and e["action"] == "downgraded":
            lines.insert(0, "Undone by going back:")
        if not lines and e["action"] != "removed":
            test = str(e.get("to", "")).endswith("+dev")
            lines = ["Test build with uncommitted changes." if test else "No change notes for this version."]
        for line in lines:
            item = view.create_text(S(14), bottom + S(3), anchor="nw", text=line, font=app.f_small, fill=MUTED,
                                    width=wide - S(28), tags="note")
            bottom = view.bbox(item)[3]
        bottom += S(10)
        back = view.create_image(0, y, anchor="nw", tags="card",
                                 image=app.art.box(wide / app.scale, (bottom - y) / app.scale, 10, PANEL, BORDER))
        view.tag_lower(back)
        return bottom

    def _bar(self):
        """The scroll bar beside the list, when it doesn't all fit."""
        S, c = self.app.S, self.box
        self._pin()
        c.delete("bar")
        if self.total <= self.shown:
            return
        x = S(self.WIDE - SIDE) - S(3)
        start = self.shown * (self.view.canvasy(0) / self.total)
        c.create_line(x, self.top, x, self.top + self.shown, width=S(5), capstyle="round", fill=BG, tags="bar")
        c.create_line(x, self.top + start, x, self.top + start + self.shown * self.shown / self.total, width=S(5),
                      capstyle="round", fill=BLUE, tags="bar")

    def _wheel(self, event):
        if not self.scroller:
            def jump(notches):
                self.view.yview_scroll(self.app.S(48) * (1 if notches > 0 else -1), "units")
            self.scroller = scrolling.Scroller(self.view, lambda: self.app.look["smooth_scroll"], jump,
                                               lambda: self.app.S(64), self._bar)
        self.scroller.wheel(event.delta)
        return "break"                                        # don't scroll the mod list behind


class VersionDialog(Modal):
    """Which version of a mod to use: newest first, with a button to roll back (or forward) to each."""
    WIDE, ROWS, HIGH = 520, 5, 58

    def __init__(self, app, name, rows, held, on_pick):
        """rows: [{"key", "title", "note", "problem" (why it can't be chosen, or ""), "action" (button, or "")}]"""
        self.name, self.rows, self.held, self.on_pick, self.first = name, rows, held, on_pick, 0
        super().__init__(app)
        bind_wheel(self.box, self._wheel)

    def draw(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("all")
        w, left, right = S(self.WIDE), S(SIDE), S(self.WIDE - SIDE)
        c.create_text(w // 2, S(34), text="Versions", font=app.f_hero, fill=TEXT)
        c.create_text(w // 2, S(66), text=self.name, font=app.f_key, fill=BLUE_HI, width=right - left)
        text = ("Held at this version: update alerts are off for this mod. Pick the latest to turn them back on."
                if self.held else "A version you roll back to stays until you pick a newer one.")
        message = c.create_text(w // 2, S(84), anchor="n", text=text, font=app.f_body, fill=TEXT, justify="center",
                                width=right - left)
        self.list_top = c.bbox(message)[3] + S(16)
        self._rows()
        y = self.list_top + min(self.ROWS, len(self.rows)) * S(self.HIGH)
        if len(self.rows) > self.ROWS:
            c.create_text(left, y + S(30), anchor="w", font=app.f_small, fill=MUTED,
                          text="%d versions \u2013 scroll for older ones" % len(self.rows))
        y += S(12)
        self.button(right - S(110), y, 110, "Close", self.close, "close")
        self.finish(w, y + S(36) + S(24))

    def _rows(self):
        app, S, c = self.app, self.app.S, self.box
        c.delete("row")
        left, right = S(SIDE), S(self.WIDE - SIDE)
        scrolls = len(self.rows) > self.ROWS
        wide = self.WIDE - 2 * SIDE - (14 if scrolls else 0)
        for n, row in enumerate(self.rows[self.first:self.first + self.ROWS]):
            y = self.list_top + n * S(self.HIGH)
            current = not row["action"] and not row["problem"]
            c.create_image(left, y, anchor="nw", tags="row",
                           image=app.art.box(wide, self.HIGH - 8, 10, PANEL, BLUE if current else BORDER))
            c.create_text(left + S(14), y + S(16), anchor="w", text=row["title"], font=app.f_head, fill=TEXT,
                          tags=("row", "title"))
            c.create_text(left + S(14), y + S(35), anchor="w", text=row["problem"] or row["note"], font=app.f_small,
                          fill=RED if row["problem"] else MUTED, tags="row", width=S(wide - 150))
            if row["action"] and not row["problem"]:
                tag = "pick%d" % (self.first + n)
                x = left + S(wide - 110)
                c.create_image(x, y + S(8), anchor="nw", image=app.art.box(100, 34, 9, BLUE), tags=("row", tag))
                c.create_text(x + S(50), y + S(25), text=row["action"], font=app.f_head, fill="#FFFFFF",
                              tags=("row", tag))
                self.clickable(tag, lambda key=row["key"]: self.pick(key))
            elif current:
                c.create_text(left + S(wide - 60), y + S(25), text="\u2714  In use", font=app.f_head, fill=BLUE_HI,
                              tags="row")
        if scrolls:
            height = self.ROWS * S(self.HIGH) - S(8)
            start = height * self.first / len(self.rows)
            c.create_line(right - S(3), self.list_top, right - S(3), self.list_top + height, width=S(5),
                          capstyle="round", fill=BG, tags="row")
            c.create_line(right - S(3), self.list_top + start, right - S(3),
                          self.list_top + start + height * self.ROWS / len(self.rows), width=S(5), capstyle="round",
                          fill=BLUE, tags="row")

    def _wheel(self, event):
        first = min(max(0, self.first - (1 if event.delta > 0 else -1)), max(0, len(self.rows) - self.ROWS))
        if first != self.first:
            self.first = first
            self._rows()
        return "break"

    def pick(self, key):
        self.close()
        self.on_pick(key)
