"""Mouse-wheel scrolling of a canvas: in jumps, or gliding to where the jumps would have landed."""

FRAME_MS, EASE = 12, 0.26                              # each frame covers this share of the way left


class Scroller:
    def __init__(self, canvas, smooth, jump, step, moved=None):
        """smooth(): is gliding wanted now. jump(notches): the plain way. step(): pixels one wheel notch glides.
        moved(): called after every frame (to redraw a scroll bar, say)."""
        self.canvas, self.smooth, self.jump, self.step, self.moved = canvas, smooth, jump, step, moved
        self.job, self.target = None, 0

    def wheel(self, delta):
        """delta as Tk gives it: +120 is one notch up; touchpads send smaller amounts."""
        notches = -delta / 120.0
        if not self.smooth():
            self.stop()
            self.jump(notches)
            self._tell()
            return
        top = self.canvas.canvasy(0)
        start = self.target if self.job else top
        self.target = max(0, min(start + notches * self.step(), self._lowest()))
        if not self.job:
            self._frame()

    def stop(self):
        if self.job:
            self.canvas.after_cancel(self.job)
            self.job = None

    def _height(self):
        region = str(self.canvas.cget("scrollregion")).split()
        return float(region[3]) if len(region) == 4 else 0

    def _lowest(self):
        return max(0, self._height() - self.canvas.winfo_height())

    def _frame(self):
        self.job = None
        height = self._height()
        if height <= 0:
            return
        self.target = min(self.target, self._lowest())           # the list may have shrunk meanwhile
        top = self.canvas.canvasy(0)
        left = self.target - top
        if abs(left) < 0.5:
            return
        move = left * EASE
        if abs(move) < 1:
            move = 1 if left > 0 else -1
        self.canvas.yview_moveto((top + move) / height)
        self._tell()                                             # first, so one redraw shows everything in place
        self.canvas.update_idletasks()
        if self.canvas.canvasy(0) != top:                        # stuck means there is nowhere further to go
            self.job = self.canvas.after(FRAME_MS, self._frame)

    def _tell(self):
        if self.moved:
            self.moved()
