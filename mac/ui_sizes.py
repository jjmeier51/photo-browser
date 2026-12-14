"""The sizes the person chooses for Photo Browser for Mac (Settings… ▸ Sizes): text, tiles and the whole interface.

- **Text** — every word in the app (menus, lists, the names under tiles), as a share of the system's size. Applied
  at once: it rides on the app's font, which the theme already rebuilds (`photo_browser.apply_theme`).
- **Tiles** — every grid's thumbnails, on top of each window's own size slider (`Pane.tile_px`). Applied at once.
- **Interface** — windows, buttons, text, everything: Qt's scale factor, which can only be set before the app
  starts (`apply_interface_scale`, called first thing in `main`), so a change takes a relaunch.

Kept in the app's settings (`app_identity.settings()`, keys under `sizes/`), as percentages.
"""
from __future__ import annotations

import os

import app_identity

TEXT = (80, 160, 100)          # (smallest, largest, default) %
TILES = (60, 200, 100)
INTERFACE = (85, 100, 115, 130, 150)       # the choices: Qt scales best by these steps


def _pct(key: str, lo: int, hi: int, default: int) -> int:
    try:
        v = int(float(app_identity.settings().value(f"sizes/{key}", default)))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def text_pct() -> int:
    return _pct("text", TEXT[0], TEXT[1], TEXT[2])


def tiles_pct() -> int:
    return _pct("tiles", TILES[0], TILES[1], TILES[2])


def interface_pct() -> int:
    v = _pct("interface", INTERFACE[0], INTERFACE[-1], 100)
    return min(INTERFACE, key=lambda c: abs(c - v))


def text() -> float:
    return text_pct() / 100.0


def tiles() -> float:
    return tiles_pct() / 100.0


def set_value(key: str, pct: int) -> None:
    app_identity.settings().setValue(f"sizes/{key}", int(pct))


_launched = 100


def launched_pct() -> int:
    """The interface size this run started with (what a change is measured against: it needs a relaunch)."""
    return _launched


def apply_interface_scale() -> None:
    """Before the QApplication exists: the chosen interface size as Qt's scale factor (left alone when the person
    has set QT_SCALE_FACTOR themselves, or at 100 %)."""
    global _launched
    if "QT_SCALE_FACTOR" in os.environ:
        return
    pct = interface_pct()
    _launched = pct
    if pct != 100:
        os.environ["QT_SCALE_FACTOR"] = f"{pct / 100.0:g}"
