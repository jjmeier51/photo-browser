"""Liquid Glass for Photo Browser for Mac — Apple's 2025 look (macOS Tahoe) as far as Qt can draw it.

What Apple's guidance asks (HIG Toolbars / Sidebars, WWDC25 "Get to know the new design system", Dec 21 notes in
docs/feature-notes.md §6cd): controls float on a glass layer **above** the content, in **groups** — related tool
buttons share one capsule; **capsules** (a radius half the height) for buttons and fields; **concentric** corners
(an inner radius = the outer one less the padding between them); the **sidebar is an inset glass panel** floating in
the window rather than a strip with a line beside it; **fewer hard dividers**; colour used sparingly, for what's
chosen.

Qt has no refraction or live blur behind a widget, so the material is imitated: a pane of the theme's own colour a
little lighter at the top (`top`), a fine bright edge (`edge`) and a softer, see-through fill (`fill`), on the window's
colour. Nothing here is drawn over photos or videos. Settings ▸ Look ▸ Liquid Glass turns it off (`on`) — the
look before it, exactly.
"""
from __future__ import annotations

import app_identity

KEY = "look/glass"

OUTER = 14          # the sidebar panel's corner radius (inset 8 px in the window)
INSET = 8
CAPSULE = 15        # buttons and the search field: about half their height
ROW = OUTER - 6     # a sidebar row's highlight, concentric with the panel (its rows sit 6 px in)


def on() -> bool:
    return str(app_identity.settings().value(KEY, "true")).lower() != "false"


def set_on(value: bool) -> None:
    app_identity.settings().setValue(KEY, "true" if value else "false")


def _rgb(hex_or_css: str) -> tuple[int, int, int] | None:
    c = str(hex_or_css).strip()
    if c.startswith("#") and len(c) in (7, 9):
        return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    return None


def rgba(color: str, alpha: float) -> str:
    rgb = _rgb(color)
    if rgb is None:
        return color
    return f"rgba({rgb[0]},{rgb[1]},{rgb[2]},{max(0.0, min(1.0, alpha)):.3f})"


def colours(t) -> dict[str, str]:
    """The glass's colours for a theme: the panel's own colour, lit from above, with a bright edge."""
    base = getattr(t, "panel", None) or getattr(t, "header", "#FFFFFF")
    if t.dark:
        return {"top": "rgba(255,255,255,0.11)", "fill": "rgba(255,255,255,0.05)",
                "edge": "rgba(255,255,255,0.16)", "pane_top": rgba(base, 0.92), "pane": rgba(base, 0.78),
                "line": "rgba(255,255,255,0.07)", "press": "rgba(255,255,255,0.14)"}
    return {"top": "rgba(255,255,255,0.92)", "fill": "rgba(255,255,255,0.58)",
            "edge": "rgba(0,0,0,0.09)", "pane_top": rgba(base, 0.96), "pane": rgba(base, 0.80),
            "line": "rgba(0,0,0,0.06)", "press": "rgba(0,0,0,0.07)"}


def stylesheet(t) -> str:
    """Rules added after the theme's own when the look is on."""
    g = colours(t)
    glass = f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {g['top']}, stop:1 {g['fill']})"
    pane = f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {g['pane_top']}, stop:1 {g['pane']})"
    return f"""
        #Sidebar {{ background: {t.window}; border: none; }}
        QFrame#SidebarGlass {{ background: {pane}; border: 1px solid {g['edge']}; border-radius: {OUTER}px;
                               margin: {INSET}px 2px {INSET}px {INSET}px; }}
        #PaneHeader {{ background: {t.header}; border-bottom: 1px solid {g['line']}; }}
        #PathBar, #StatusBar {{ border-top: 1px solid {g['line']}; }}
        #ActionBar {{ border-top: 1px solid {g['line']}; }}
        QFrame#GlassGroup {{ background: {glass}; border: 1px solid {g['edge']}; border-radius: {CAPSULE}px; }}
        QFrame#GlassGroup QToolButton#Nav, QFrame#GlassGroup QToolButton#Seg {{ border-radius: {CAPSULE - 3}px; }}
        QFrame#GlassGroup QToolButton#Nav:hover, QFrame#GlassGroup QToolButton#Seg:hover {{ background: {g['press']}; }}
        QFrame#GlassGroup QToolButton#Seg:checked {{ background: {rgba(t.accent, 0.22 if t.dark else 0.16)}; }}
        QLineEdit#Search {{ background: {glass}; border: 1px solid {g['edge']}; border-radius: 12px;
                            padding: 3px 9px; }}
        QLineEdit#Search:focus {{ border-color: {t.accent}; }}
        QPushButton {{ border-radius: {CAPSULE - 1}px; padding: 5px 16px; }}
        QPushButton:focus {{ padding: 4px 15px; }}
        QPushButton#SegLeft {{ border-top-left-radius: {CAPSULE - 1}px; border-bottom-left-radius: {CAPSULE - 1}px; }}
        QPushButton#SegRight {{ border-top-right-radius: {CAPSULE - 1}px; border-bottom-right-radius: {CAPSULE - 1}px; }}
        QComboBox {{ border-radius: 9px; }}
        QMenu {{ border-radius: 12px; padding: 5px; }}
        QMenu::item {{ border-radius: 7px; }}
        QToolTip {{ border-radius: 8px; }}
        #RoleChip {{ border-radius: 9px; }}
        #FsChip {{ border-radius: 8px; }}
    """


def toast_sheet(t, fg: str, bg: str) -> str:
    """The toast as a floating glass capsule (the reverse of the window, as before, so it stands off the pictures)."""
    edge = "rgba(255,255,255,0.55)" if not t.dark else "rgba(0,0,0,0.25)"
    top = rgba(bg, 0.97)
    low = rgba(bg, 0.90)
    return (f"#Toast {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {top}, stop:1 {low}); "
            f"border-radius: 18px; border: 1px solid {edge}; }}"
            f"#ToastText {{ color: {fg}; font-size: 12px; background: transparent; }}"
            f"QPushButton#ToastButton {{ background: {t.accent}; color: {t.on_accent}; border: none; "
            "border-radius: 11px; padding: 3px 12px; min-height: 0; font-size: 12px; font-weight: 600; }")
