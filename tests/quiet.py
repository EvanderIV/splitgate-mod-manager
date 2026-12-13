"""Keeps the window tests out of the way: on Windows they run on a desktop of their own, which is never shown.

Windows made there cannot take the keyboard, cover anything or reach the pointer, yet lay out and respond as usual.
Import this and call go_quiet() before the first window is made. Set SGMM_TEST_VISIBLE=1 to watch the tests instead.

For screenshot scripts: grab(window) photographs a window on the hidden desktop (ImageGrab would only see yours).
"""
import ctypes
import os
import sys

DESKTOP = "sgmm-tests"
_desktop = None                                       # kept open for as long as this process runs


def wanted():
    return sys.platform == "win32" and os.environ.get("SGMM_TEST_VISIBLE") != "1"


def go_quiet():
    """Move this thread to the hidden desktop. True if it is (now) there; False leaves things as they were."""
    global _desktop
    if _desktop or not wanted():
        return bool(_desktop)
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateDesktopW.restype = wintypes.HANDLE
    user32.CreateDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                      wintypes.DWORD, ctypes.c_void_p]
    user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    desktop = user32.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)            # GENERIC_ALL
    if desktop and user32.SetThreadDesktop(desktop):                   # refused once this thread owns a window
        _desktop = desktop
        _private_clipboard()
        _fine_timers()
        return True
    error = ctypes.get_last_error()
    if desktop:
        user32.CloseDesktop(desktop)
    sys.stderr.write("tests: no hidden desktop (Windows error %d), windows will be visible\n" % error)
    return False


def _fine_timers():
    """Windows gives programs with nothing on screen coarse 15 ms timers, which slows every animation and wait."""
    try:
        class Throttling(ctypes.Structure):
            _fields_ = [("version", ctypes.c_ulong), ("control", ctypes.c_ulong), ("state", ctypes.c_ulong)]
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetProcessInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
        keep = Throttling(1, 4, 0)                 # about "ignore timer resolution requests": switched off
        kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), 4, ctypes.byref(keep), ctypes.sizeof(keep))
        ctypes.WinDLL("winmm").timeBeginPeriod(1)  # ends with the process
    except (AttributeError, OSError):
        pass                                       # only speed is at stake


def _private_clipboard():
    """The clipboard is shared between desktops: without this, tests that copy something would overwrite yours."""
    import tkinter
    held = [""]

    def clear(self, **_kw):
        held[0] = ""

    def append(self, text, **_kw):
        held[0] += text
    tkinter.Misc.clipboard_clear = clear
    tkinter.Misc.clipboard_append = append
    tkinter.Misc.clipboard_get = lambda self, **_kw: held[0]


def grab(window):
    """A PIL image of a Tk window (its client area), wherever it is."""
    from ctypes import wintypes
    from PIL import Image
    window.update()
    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    for function in (user32.GetDC, gdi32.CreateCompatibleDC, gdi32.CreateCompatibleBitmap, gdi32.SelectObject,
                     user32.GetParent):
        function.restype = ctypes.c_void_p
    user32.GetDC.argtypes = user32.GetParent.argtypes = gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.argtypes = [ctypes.c_void_p] * 2
    gdi32.DeleteObject.argtypes = gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
    user32.ReleaseDC.argtypes = [ctypes.c_void_p] * 2
    user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT]
    hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, w, h)
    old = gdi32.SelectObject(memory, bitmap)
    try:
        if not user32.PrintWindow(hwnd, memory, 2):                    # 2: everything, child widgets too
            raise OSError("Windows could not draw the window")

        class Header(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                        ("planes", wintypes.WORD), ("bits", wintypes.WORD), ("rest", wintypes.DWORD * 6)]
        header = Header(ctypes.sizeof(Header), w, -h, 1, 32)           # negative height: rows from the top down
        pixels = ctypes.create_string_buffer(w * h * 4)
        gdi32.SelectObject(memory, old)
        gdi32.GetDIBits(memory, bitmap, 0, h, pixels, ctypes.byref(header), 0)
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)
    image = Image.frombuffer("RGB", (w, h), pixels, "raw", "BGRX", 0, 1)
    x, y = window.winfo_rootx() - rect.left, window.winfo_rooty() - rect.top
    return image.crop((x, y, x + window.winfo_width(), y + window.winfo_height()))
