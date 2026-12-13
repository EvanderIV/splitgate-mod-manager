"""The player's appearance choices (the sliders button at the top right), and putting them into effect.

The colours are plain names (BG, TEXT, ...) that each window module imports from gui, so switching palettes means
giving those names their new values in every module that holds one. Widgets read them as they are built: after a
change the window rebuilds itself (App.restyle).
"""
import sys

from . import paths

CHOICES = (("smooth_scroll", "Smooth scrolling", "The wheel glides instead of jumping"),
           ("mono_font", "Monospace text", "A fixed-width font throughout"),
           ("high_contrast", "High contrast", "Brighter text, stronger edges"))
DEFAULTS = {"smooth_scroll": True, "mono_font": False, "high_contrast": False}

# gui's palette (and the switch's "off" track) with more distance between text, panels and edges
HIGH = {"BG": "#02040A", "PANEL": "#0C1327", "PANEL_HI": "#1D2B55", "BORDER": "#6F86C9", "TEXT": "#FFFFFF",
        "MUTED": "#D3DCF5", "DIM": "#ACBBE2", "BLUE": "#1C66EA", "BLUE_HI": "#8FBDFF", "ORANGE": "#FF8A55",
        "GREEN": "#4DF29B", "RED": "#FF7F8B", "TRACK": "#4B5B91"}
_normal = {}                                          # the same names as designed, noted before the first change


def load():
    saved = paths.load_config().get("look")
    saved = saved if isinstance(saved, dict) else {}
    return {key: saved[key] if isinstance(saved.get(key), bool) else default for key, default in DEFAULTS.items()}


def save(key, on):
    cfg = paths.load_config()
    cfg["look"] = dict(load(), **{key: bool(on)})
    paths.save_config(cfg)


def use_palette(high):
    from . import gui
    if not _normal:
        _normal.update({name: getattr(gui, name) for name in HIGH})
    wanted = HIGH if high else _normal
    package = gui.__name__.rpartition(".")[0] + "."
    for module_name, module in list(sys.modules.items()):
        if module is None or not module_name.startswith(package) or module_name == __name__:
            continue
        for name, value in wanted.items():
            if vars(module).get(name) in (_normal[name], HIGH[name]):
                setattr(module, name, value)
    # what a few modules work out from the palette
    from . import icons, popover
    gui.Btn.STYLES = gui.button_styles()
    icons.KINDS = icons.kinds()
    icons.IDLE = 0.95 if high else 0.55
    popover.OUTLINE = "#93AEF5" if high else "#3D5CAE"


def apply(choices):
    """Colours, and the font of the text drawn as pictures. The window's own fonts are App.make_fonts()."""
    use_palette(choices["high_contrast"])
    from . import setup_screen
    setup_screen.MONO = choices["mono_font"]


def mono_family(families):
    """The nicest fixed-width font this computer has."""
    for name in ("Cascadia Mono", "Consolas", "JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono",
                 "Liberation Mono"):
        if name in families:
            return name
    return "Courier"                                   # Tk always finds something for this one
