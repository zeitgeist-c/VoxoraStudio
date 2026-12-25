"""Central design tokens and application styling for Voxora Studio."""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette

from .icons import (
    action_icon,
    application_icon,
    apply_icon,
    asset_path,
    button_icon,
    menu_icon,
    navigation_icon,
    ui_icon,
)


# Brand colors live with the visual system rather than being repeated in QSS.
ACCENT = "#8B7CF8"
ACCENT_SECONDARY = "#2DD4BF"

_STRUCTURE_TOKENS: dict[str, dict[str, int | float]] = {
    "radius": {
        "small": 6,
        "medium": 9,
        "large": 12,
        "card": 14,
        "pill": 999,
    },
    "spacing": {
        "xxs": 4,
        "xs": 6,
        "sm": 8,
        "md": 12,
        "lg": 16,
        "xl": 20,
        "xxl": 24,
    },
    "control": {
        "small_height": 28,
        "medium_height": 36,
        "large_height": 44,
        "icon_size": 17,
    },
    "typography": {
        "page_title": 17,
        "dialog_title": 14,
        "card_title": 11,
        "body": 9.5,
        "subtitle": 9,
        "caption": 8.5,
        "badge": 8,
    },
    "motion": {
        "fast_ms": 110,
        "standard_ms": 150,
        "sidebar_ms": 170,
    },
}

_DARK_COLORS = {
    "window": "#1C1F26",
    "surface": "#252932",
    "surface_alt": "#20242D",
    "surface_raised": "#2E3340",
    "surface_hover": "#363C4B",
    "sidebar": "#181B22",
    "sidebar_hover": "#262B36",
    "sidebar_active": "#2B264A",
    "border": "#3A4050",
    "border_strong": "#4E566B",
    "divider": "#2D3240",
    "text": "#F3F5F9",
    "text_secondary": "#CFD5E3",
    "text_muted": "#9BA3B8",
    "text_disabled": "#6A7287",
    "placeholder": "#7E879E",
    "accent": ACCENT,
    "accent_hover": "#9D90FA",
    "accent_pressed": "#7261E8",
    "accent_soft": "#2B264A",
    "accent_border": "#6D5CE7",
    "accent_text": "#FFFFFF",
    "accent_glow": "#8B7CF8",
    "secondary": ACCENT_SECONDARY,
    "secondary_hover": "#5EEAD4",
    "secondary_soft": "#102826",
    "selection": "#3F357A",
    "selection_text": "#FFFFFF",
    "focus": "#A89BFC",
    "danger": "#F46E82",
    "danger_hover": "#E8566D",
    "danger_pressed": "#CF4259",
    "danger_soft": "#361D23",
    "danger_border": "#7A3644",
    "warning": "#F2C15A",
    "warning_soft": "#342B18",
    "warning_border": "#755D26",
    "success": "#4ADE80",
    "success_soft": "#1A3327",
    "success_border": "#2E6B4F",
    "info": "#60B9FA",
    "info_soft": "#1A2E40",
    "info_border": "#2E5E85",
    "scrollbar": "#474F63",
    "scrollbar_hover": "#5E6780",
}

_LIGHT_COLORS = {
    "window": "#F5F6F8",
    "surface": "#FFFFFF",
    "surface_alt": "#F8F9FB",
    "surface_raised": "#EFF1F5",
    "surface_hover": "#E6E9F0",
    "sidebar": "#FAFBFD",
    "sidebar_hover": "#EFF1F6",
    "sidebar_active": "#EFEAFF",
    "border": "#DFE3EC",
    "border_strong": "#C2C8D6",
    "divider": "#E8EBF2",
    "text": "#161822",
    "text_secondary": "#434A5E",
    "text_muted": "#6B7387",
    "text_disabled": "#9CA3B4",
    "placeholder": "#8B93A6",
    "accent": "#634AE8",
    "accent_hover": "#543CD9",
    "accent_pressed": "#4630BF",
    "accent_soft": "#EFEAFF",
    "accent_border": "#B7A6FA",
    "accent_text": "#FFFFFF",
    "accent_glow": "#634AE8",
    "secondary": "#0D9488",
    "secondary_hover": "#0F766E",
    "secondary_soft": "#E6F7F5",
    "selection": "#DDD6FE",
    "selection_text": "#1E1547",
    "focus": "#634AE8",
    "danger": "#C83753",
    "danger_hover": "#B22843",
    "danger_pressed": "#981F37",
    "danger_soft": "#FFF1F4",
    "danger_border": "#E9AAB6",
    "warning": "#9A6708",
    "warning_soft": "#FFF8E1",
    "warning_border": "#E4C874",
    "success": "#147A52",
    "success_soft": "#EAF8F1",
    "success_border": "#92D1B4",
    "info": "#156A99",
    "info_soft": "#ECF7FD",
    "info_border": "#94CCE8",
    "scrollbar": "#BFC6D4",
    "scrollbar_hover": "#99A2B5",
}

# Public snapshots are intentionally read-only by convention.  Use
# ``theme_tokens`` to receive a defensive copy for local calculations.
DARK_THEME_TOKENS = {"name": "dark", "colors": _DARK_COLORS, **_STRUCTURE_TOKENS}
LIGHT_THEME_TOKENS = {"name": "light", "colors": _LIGHT_COLORS, **_STRUCTURE_TOKENS}
THEME_TOKENS = {"dark": DARK_THEME_TOKENS, "light": LIGHT_THEME_TOKENS}


def _system_theme(app) -> str:
    """Resolve and remember the native color scheme before we replace it."""
    if app is None:
        return "dark"

    try:
        remembered = app.property("voxoraSystemTheme")
    except (AttributeError, RuntimeError):
        remembered = None

    resolved: str | None = None
    try:
        scheme = app.styleHints().colorScheme()
        scheme_name = getattr(scheme, "name", str(scheme)).lower()
        if scheme == Qt.ColorScheme.Dark or "dark" in scheme_name:
            resolved = "dark"
        elif scheme == Qt.ColorScheme.Light or "light" in scheme_name:
            resolved = "light"
    except (AttributeError, RuntimeError, TypeError):
        pass

    # Older Qt releases do not expose colorScheme().  In that case retain the
    # palette result captured before Voxora first installed its own palette.
    if resolved is None and remembered in {"dark", "light"}:
        return remembered

    if resolved is None:
        try:
            window = app.palette().color(QPalette.ColorRole.Window)
            text = app.palette().color(QPalette.ColorRole.WindowText)
            # Relative lightness is more reliable for high-contrast palettes.
            resolved = "dark" if window.lightness() < text.lightness() else "light"
        except (AttributeError, RuntimeError, TypeError):
            resolved = "dark"

    try:
        app.setProperty("voxoraSystemTheme", resolved)
    except (AttributeError, RuntimeError):
        pass
    return resolved


def resolve_theme(app, theme: str | None) -> str:
    """Resolve ``light``, ``dark`` or ``system`` to a concrete theme.

    Missing, malformed and future/unknown values deliberately fall back to the
    dark studio theme, which is the safe default for a fresh installation.
    """
    requested = theme.strip().lower() if isinstance(theme, str) else ""
    if requested == "system":
        return _system_theme(app)
    return requested if requested in {"dark", "light"} else "dark"


def theme_tokens(theme: str | None, app=None) -> dict[str, Any]:
    """Return a defensive token snapshot for a requested theme."""
    resolved = resolve_theme(app, theme)
    return deepcopy(THEME_TOKENS[resolved])


def current_theme(app=None) -> str:
    """Return the active resolved theme, defaulting safely to dark."""
    if app is None:
        try:
            from PyQt6.QtWidgets import QApplication

            app = QApplication.instance()
        except (ImportError, RuntimeError):
            app = None
    if app is not None:
        try:
            active = app.property("voxoraTheme")
            if active in {"dark", "light"}:
                return active
        except (AttributeError, RuntimeError):
            pass
    return "dark"


def _application_palette(colors: dict[str, str]) -> QPalette:
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: "window",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.Base: "surface",
        QPalette.ColorRole.AlternateBase: "surface_alt",
        QPalette.ColorRole.ToolTipBase: "surface_raised",
        QPalette.ColorRole.ToolTipText: "text",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.Button: "surface_raised",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.BrightText: "accent_text",
        QPalette.ColorRole.Light: "surface_hover",
        QPalette.ColorRole.Midlight: "surface_raised",
        QPalette.ColorRole.Mid: "border",
        QPalette.ColorRole.Dark: "border_strong",
        QPalette.ColorRole.Shadow: "window",
        QPalette.ColorRole.Highlight: "accent",
        QPalette.ColorRole.HighlightedText: "selection_text",
        QPalette.ColorRole.Link: "secondary",
        QPalette.ColorRole.LinkVisited: "accent",
        QPalette.ColorRole.PlaceholderText: "placeholder",
    }
    for role, token in roles.items():
        palette.setColor(role, QColor(colors[token]))

    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
        QPalette.ColorRole.PlaceholderText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["text_disabled"]))
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Button,
        QColor(colors["surface_alt"]),
    )
    palette.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Highlight,
        QColor(colors["border_strong"]),
    )
    return palette


def apply_application_theme(app, theme: str | None) -> str:
    """Apply a tokenized theme and return the resolved ``dark``/``light`` name."""
    if app is not None:
        _system_theme(app)
    resolved = resolve_theme(app, theme)
    if app is None:
        return resolved

    tokens = THEME_TOKENS[resolved]
    colors = tokens["colors"]
    app.setStyle("Fusion")
    app.setProperty("voxoraTheme", resolved)
    app.setProperty("voxoraAccentGlow", colors["accent_glow"])
    app.setProperty("voxoraIconForeground", colors["text"])
    app.setProperty("voxoraIconMuted", colors["text_muted"])
    app.setProperty("voxoraIconAccent", colors["accent_hover"])
    app.setProperty("voxoraIconDanger", colors["danger"])
    app.setProperty("voxoraIconContrast", colors["accent_text"])
    app.setProperty("voxoraIconDisabled", colors["text_disabled"])
    app.setPalette(_application_palette(colors))
    app.setStyleSheet(_stylesheet(resolved))

    # Theme-aware QIconEngine instances read the properties above.  Scheduling
    # a repaint makes already-mounted icons update in the same theme pass.
    try:
        for widget in app.allWidgets():
            refresh_icon = getattr(widget, "refresh_icon", None)
            if callable(refresh_icon):
                refresh_icon()
            widget.update()
    except (AttributeError, RuntimeError):
        pass
    return resolved


def _stylesheet(theme: str) -> str:
    t = THEME_TOKENS[resolve_theme(None, theme)]
    c = t["colors"]
    r = t["radius"]
    s = t["spacing"]
    h = t["control"]
    ty = t["typography"]

    # Combo and spin box arrows: once QSS sub-controls are styled,
    # Qt draws no arrow of its own; without artwork the fields look like plain text.
    suffix = "" if t["name"] == "dark" else "-light"
    combo_arrow = asset_path(f"spin-down{suffix}.svg").replace("\\", "/")
    spin_up_arrow = asset_path(f"spin-up{suffix}.svg").replace("\\", "/")
    spin_down_arrow = asset_path(f"spin-down{suffix}.svg").replace("\\", "/")
    combo_arrow_disabled = asset_path(f"spin-down{suffix}-disabled.svg").replace("\\", "/")
    spin_up_arrow_disabled = asset_path(f"spin-up{suffix}-disabled.svg").replace("\\", "/")
    spin_down_arrow_disabled = asset_path(f"spin-down{suffix}-disabled.svg").replace("\\", "/")
    check_icon = asset_path("check-white.svg").replace("\\", "/")
    primary_focus_color = "#FFFFFF" if t["name"] == "dark" else "#2E1E8F"
    slider_handle_bg = c["text"] if t["name"] == "dark" else c["surface"]

    return f"""
    * {{
        font-family: "Segoe UI Variable Text", "Segoe UI", "Inter";
        font-size: {ty['body']}pt;
    }}
    QWidget {{
        color: {c['text']};
        selection-background-color: {c['selection']};
        selection-color: {c['selection_text']};
    }}
    QWidget:disabled {{ color: {c['text_disabled']}; }}
    QMainWindow, QDialog, QMessageBox {{
        background: {c['window']};
        color: {c['text']};
    }}
    QWidget#appShell, QWidget#pageRoot {{ background: {c['window']}; }}
    QWidget#pageBody, QStackedWidget#workspacePages, QStackedWidget#pageActionStack {{
        background: transparent;
        border: none;
    }}
    QStackedWidget {{ background: transparent; border: none; }}

    /* Sidebar and brand lockup */
    QFrame#sidebar {{
        background: {c['sidebar']};
        border: none;
        border-right: 1px solid {c['divider']};
    }}
    QLabel#brandTitle {{
        color: {c['text']};
        font-size: 10.5pt;
        font-weight: 700;
        letter-spacing: 0.4px;
    }}
    QLabel#brandVersion {{
        color: {c['text_muted']};
        font-size: {ty['badge']}pt;
        font-weight: 600;
        padding: 2px 7px;
        border: 1px solid {c['border']};
        border-radius: {r['small']}px;
        background: {c['surface']};
    }}
    QLabel#brandSubtitle, QLabel#sidebarAttribution {{
        color: {c['text_muted']};
        font-size: {ty['badge']}pt;
        font-weight: 600;
    }}

    /* Selectable format tiles (Settings -> Output) */
    QFrame#formatTile, #formatTile {{
        background: {c['surface_alt']};
        border: 1px solid {c['border']};
        border-radius: {r['medium']}px;
    }}
    QFrame#formatTile:hover, #formatTile:hover {{
        background: {c['surface_raised']};
        border-color: {c['border_strong']};
    }}
    QFrame#formatTile[selected="true"], #formatTile[selected="true"] {{
        background: {c['accent_soft']};
        border: 1px solid {c['accent_border']};
    }}
    QFrame#formatTile[selected="true"]:hover, #formatTile[selected="true"]:hover {{
        border-color: {c['accent']};
    }}
    QFrame#formatTile:focus, #formatTile:focus {{
        border: 1.5px solid {c['focus']};
    }}
    QLabel#formatTileDot {{
        background: transparent;
        border: 1.5px solid {c['text_muted']};
        border-radius: 5px;
    }}
    #formatTile[selected="true"] QLabel#formatTileDot {{
        background: {c['accent']};
        border-color: {c['accent']};
    }}
    QLabel#formatTileTitle {{
        color: {c['text']};
        font-size: {ty['body']}pt;
        font-weight: 600;
    }}
    QLabel#formatTileDesc {{
        color: {c['text_muted']};
        font-size: {ty['caption']}pt;
    }}

    /* Primary sidebar navigation */
    QPushButton[nav="true"] {{
        background: transparent;
        color: {c['text_muted']};
        border: 1px solid transparent;
        border-radius: {r['medium']}px;
        padding: 8px 10px;
        text-align: left;
        font-weight: 600;
    }}
    QPushButton[nav="true"]:hover {{
        background: {c['sidebar_hover']};
        color: {c['text']};
    }}
    QPushButton[nav="true"]:pressed {{ background: {c['surface_hover']}; }}
    QPushButton[nav="true"]:focus {{ border-color: {c['border_strong']}; }}
    QPushButton[nav="true"]:checked {{
        background: {c['sidebar_active']};
        color: {c['text']};
        border-color: {c['accent_border']};
        border-left: 3px solid {c['accent']};
        font-weight: 600;
    }}
    QPushButton[nav="true"][collapsed="true"] {{
        padding: 0;
        text-align: center;
    }}
    QPushButton[nav="true"][collapsed="true"]:checked {{
        border-left: 1px solid {c['accent_border']};
        border-bottom: 3px solid {c['accent']};
    }}
    QPushButton[collapsed="true"] {{ padding: 0; }}

    /* Top navigation tabs */
    QFrame#topNav {{ background: transparent; border: none; }}
    QPushButton[topnav="true"] {{
        background: transparent;
        color: {c['text_muted']};
        border: 1px solid transparent;
        border-radius: {r['medium']}px;
        padding: 6px 13px;
        min-height: 22px;
        font-weight: 600;
    }}
    QPushButton[topnav="true"]:hover {{
        background: {c['sidebar_hover']};
        color: {c['text']};
    }}
    QPushButton[topnav="true"]:pressed {{
        padding: 6px 13px;
        background: {c['surface_hover']};
    }}
    QPushButton[topnav="true"]:focus {{
        border: 1px dashed {c['focus']};
    }}
    QPushButton[topnav="true"]:checked {{
        background: {c['sidebar_active']};
        color: {c['text']};
        border: 1px solid {c['accent_border']};
        font-weight: 600;
    }}
    QPushButton[topnav="true"]:checked:hover {{
        border-color: {c['accent']};
    }}

    /* Secondary inner navigation (Tools / Settings side menus) */
    QFrame#subNavPanel {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: {r['card']}px;
    }}
    QPushButton[subnav="true"] {{
        background: transparent;
        color: {c['text_muted']};
        border: 1px solid transparent;
        border-radius: {r['small']}px;
        padding: 7px 10px;
        min-height: 20px;
        text-align: left;
        font-weight: 600;
    }}
    QPushButton[subnav="true"]:hover {{
        background: {c['surface_raised']};
        color: {c['text']};
    }}
    QPushButton[subnav="true"]:pressed {{
        padding: 7px 10px;
        background: {c['surface_hover']};
    }}
    QPushButton[subnav="true"]:focus {{
        border: 1px dashed {c['focus']};
    }}
    QPushButton[subnav="true"]:checked {{
        background: {c['accent_soft']};
        color: {c['text']};
        border-color: {c['accent_border']};
        border-left: 3px solid {c['accent']};
        font-weight: 600;
    }}

    /* Typography and reusable surfaces */
    QLabel {{ background: transparent; color: {c['text']}; }}
    QLabel[muted="true"], QLabel#cardSubtitle, QLabel#pageSubtitle,
    QLabel#dialogSubtitle, QLabel#dialogStatus {{ color: {c['text_muted']}; }}
    QLabel#pageTitle {{
        color: {c['text']};
        font-size: {ty['page_title']}pt;
        font-weight: 700;
    }}
    QLabel#pageSubtitle {{ font-size: {ty['subtitle']}pt; }}
    QLabel#cardTitle {{
        color: {c['text']};
        font-size: {ty['card_title']}pt;
        font-weight: 600;
    }}
    QLabel#cardSubtitle {{ font-size: {ty['caption']}pt; }}
    QLabel#dialogStep {{
        color: {c['accent']};
        font-size: {ty['badge']}pt;
        font-weight: 700;
        letter-spacing: 0.8px;
    }}
    QLabel#modelMeta {{
        color: {c['text_secondary']};
        font-size: {ty['caption']}pt;
    }}
    QLabel#modelNote {{
        color: {c['text_muted']};
        font-size: {ty['caption']}pt;
    }}
    QLabel#modelWarning {{
        color: {c['warning']};
        background: {c['warning_soft']};
        border: 1px solid {c['warning_border']};
        border-radius: {r['small']}px;
        padding: 5px 9px;
        font-size: {ty['caption']}pt;
    }}
    QLabel#modelPath {{
        color: {c['text_muted']};
        font-family: "Cascadia Mono", "Consolas", monospace;
        font-size: {ty['caption']}pt;
        background: {c['surface_alt']};
        border: 1px solid {c['divider']};
        border-radius: {r['small']}px;
        padding: 5px 9px;
    }}
    QFrame#engineOption {{
        background: {c['surface_alt']};
        border: 1px solid {c['border']};
        border-radius: {r['medium']}px;
        padding: 6px 8px;
    }}
    QFrame#engineOption:hover {{
        background: {c['surface_raised']};
        border-color: {c['border_strong']};
    }}
    QLabel#dialogTitle {{
        color: {c['text']};
        font-size: {ty['dialog_title']}pt;
        font-weight: 700;
    }}
    QLabel#dialogGuidance {{ color: {c['text_secondary']}; }}
    QFrame#pageHeader, QWidget#pageHeaderActions {{ background: transparent; border: none; }}

    QFrame#sectionCard, QGroupBox {{
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: {r['card']}px;
    }}
    QFrame#sectionCard[unavailable="true"] {{
        background: {c['surface_alt']};
        border-color: {c['divider']};
    }}
    QFrame#metaStrip, QFrame#configStrip {{
        background: {c['surface_alt']};
        border: 1px solid {c['divider']};
        border-radius: {r['medium']}px;
    }}
    QFrame#emptyState {{
        background: {c['surface_alt']};
        border: 1px dashed {c['border_strong']};
        border-radius: {r['large']}px;
    }}
    QGroupBox {{
        margin-top: 12px;
        padding: 16px 14px 14px 14px;
        font-weight: 600;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        subcontrol-position: top left;
        left: 12px;
        padding: 0 6px;
        color: {c['text']};
        background: {c['surface']};
    }}
    QFrame#waveformView, QWidget#waveformView {{
        background: {c['surface_alt']};
        border: 1px solid {c['border']};
        border-radius: {r['large']}px;
    }}

    /* Semantic status pills */
    QLabel#statusPill {{
        color: {c['text_secondary']};
        background: {c['surface_raised']};
        border: 1px solid {c['border']};
        border-radius: 11px;
        padding: 2px 9px;
        font-size: {ty['badge']}pt;
        font-weight: 600;
    }}
    QLabel#statusPill[tone="info"] {{
        color: {c['info']};
        background: {c['info_soft']};
        border-color: {c['info_border']};
    }}
    QLabel#statusPill[tone="success"] {{
        color: {c['success']};
        background: {c['success_soft']};
        border-color: {c['success_border']};
    }}
    QLabel#statusPill[tone="warning"] {{
        color: {c['warning']};
        background: {c['warning_soft']};
        border-color: {c['warning_border']};
    }}
    QLabel#statusPill[tone="danger"] {{
        color: {c['danger']};
        background: {c['danger_soft']};
        border-color: {c['danger_border']};
    }}

    /* Buttons: solid primary, restrained secondary, clean ghost */
    QPushButton, QToolButton {{
        min-height: {h['medium_height'] - 16}px;
        padding: 6px 13px;
        color: {c['text']};
        background: {c['surface_raised']};
        border: 1px solid {c['border']};
        border-radius: {r['medium']}px;
        font-weight: 600;
    }}
    QPushButton:hover, QToolButton:hover {{
        color: {c['text']};
        background: {c['surface_hover']};
        border-color: {c['border_strong']};
    }}
    QPushButton:pressed, QToolButton:pressed {{
        background: {c['surface_alt']};
        border-color: {c['accent_border']};
        padding-top: 7px;
        padding-bottom: 5px;
    }}
    QPushButton:focus, QToolButton:focus {{ border: 1.5px solid {c['focus']}; }}
    QPushButton:disabled, QToolButton:disabled {{
        color: {c['text_disabled']};
        background: {c['surface_alt']};
        border-color: {c['divider']};
    }}
    QPushButton#actionButton[size="small"] {{
        min-height: {h['small_height'] - 12}px;
        padding: 4px 10px;
        font-size: {ty['caption']}pt;
        border-radius: {r['small']}px;
    }}
    QPushButton#actionButton[size="large"] {{
        min-height: {h['large_height'] - 16}px;
        padding: 9px 18px;
        font-size: 10pt;
    }}

    QPushButton#actionButton[variant="primary"],
    QPushButton[buttonRole="primary"], QPushButton[primary="true"] {{
        color: {c['accent_text']};
        background: {c['accent']};
        border: 1px solid {c['accent_hover']};
        font-weight: 600;
    }}
    QPushButton#actionButton[variant="primary"]:hover,
    QPushButton[buttonRole="primary"]:hover, QPushButton[primary="true"]:hover {{
        background: {c['accent_hover']};
        border-color: {c['accent_hover']};
    }}
    QPushButton#actionButton[variant="primary"]:pressed,
    QPushButton[buttonRole="primary"]:pressed, QPushButton[primary="true"]:pressed {{
        background: {c['accent_pressed']};
        border-color: {c['accent_pressed']};
    }}
    QPushButton#actionButton[variant="primary"]:focus,
    QPushButton[buttonRole="primary"]:focus, QPushButton[primary="true"]:focus {{
        border: 2px solid {primary_focus_color};
    }}

    QPushButton#actionButton[variant="secondary"], QPushButton[buttonRole="secondary"] {{
        color: {c['text']};
        background: {c['surface_raised']};
        border-color: {c['border']};
    }}
    QPushButton#actionButton[variant="secondary"]:hover, QPushButton[buttonRole="secondary"]:hover {{
        color: {c['text']};
        background: {c['surface_hover']};
        border-color: {c['border_strong']};
    }}

    QPushButton#actionButton[variant="ghost"], QPushButton[buttonRole="ghost"] {{
        color: {c['text_secondary']};
        background: transparent;
        border-color: transparent;
    }}
    QPushButton#actionButton[variant="ghost"]:hover, QPushButton[buttonRole="ghost"]:hover {{
        color: {c['text']};
        background: {c['surface_raised']};
        border-color: {c['border']};
    }}

    QPushButton#actionButton[variant="icon"], QPushButton[buttonRole="icon"] {{
        min-width: {h['medium_height']}px;
        max-width: {h['medium_height']}px;
        padding: 0;
        background: transparent;
        border-color: transparent;
    }}
    QPushButton#actionButton[variant="icon"][size="small"] {{
        min-width: {h['small_height']}px;
        max-width: {h['small_height']}px;
    }}
    QPushButton#actionButton[variant="icon"][size="large"] {{
        min-width: {h['large_height']}px;
        max-width: {h['large_height']}px;
    }}
    QPushButton#actionButton[variant="icon"]:hover, QPushButton[buttonRole="icon"]:hover {{
        background: {c['surface_raised']};
        border-color: {c['border']};
    }}
    QPushButton#actionButton[variant="icon"]:pressed, QPushButton[buttonRole="icon"]:pressed {{
        padding: 0;
        background: {c['surface_hover']};
    }}

    QPushButton#actionButton[variant="destructive"], QPushButton[buttonRole="destructive"],
    QPushButton[danger="true"] {{
        color: {c['danger']};
        background: {c['danger_soft']};
        border-color: {c['danger_border']};
    }}
    QPushButton#actionButton[variant="destructive"]:hover,
    QPushButton[buttonRole="destructive"]:hover, QPushButton[danger="true"]:hover {{
        color: {c['accent_text']};
        background: {c['danger_hover']};
        border-color: {c['danger_hover']};
    }}
    QPushButton#actionButton[variant="destructive"]:pressed,
    QPushButton[buttonRole="destructive"]:pressed, QPushButton[danger="true"]:pressed {{
        color: {c['accent_text']};
        background: {c['danger_pressed']};
        border-color: {c['danger_pressed']};
    }}

    QPushButton#actionButton[variant="secondary"]:focus,
    QPushButton#actionButton[variant="ghost"]:focus,
    QPushButton#actionButton[variant="icon"]:focus,
    QPushButton#actionButton[variant="destructive"]:focus,
    QPushButton[buttonRole="secondary"]:focus,
    QPushButton[buttonRole="ghost"]:focus,
    QPushButton[buttonRole="icon"]:focus,
    QPushButton[buttonRole="destructive"]:focus,
    QPushButton[danger="true"]:focus {{ border: 1.5px solid {c['focus']}; }}

    QPushButton#actionButton:disabled,
    QPushButton[buttonRole="primary"]:disabled,
    QPushButton[buttonRole="secondary"]:disabled,
    QPushButton[buttonRole="ghost"]:disabled,
    QPushButton[buttonRole="icon"]:disabled,
    QPushButton[buttonRole="destructive"]:disabled,
    QPushButton[primary="true"]:disabled, QPushButton[danger="true"]:disabled {{
        color: {c['text_disabled']};
        background: {c['surface_alt']};
        border: 1px solid {c['divider']};
    }}
    QPushButton[busy="true"] {{
        color: {c['text_muted']};
        background: {c['surface_raised']};
        border-color: {c['border_strong']};
    }}
    QPushButton#actionButton[busy="true"][variant="primary"],
    QPushButton[busy="true"][buttonRole="primary"] {{
        color: {c['accent_text']};
        background: {c['accent_pressed']};
        border: 1px solid {c['accent_border']};
    }}

    /* Text, list and numeric controls */
    QTextEdit, QPlainTextEdit, QLineEdit, QListWidget, QTreeWidget, QTableWidget,
    QComboBox, QSpinBox, QDoubleSpinBox {{
        color: {c['text']};
        background: {c['surface_alt']};
        border: 1px solid {c['border']};
        border-radius: {r['medium']}px;
        padding: 6px 10px;
    }}
    QTextEdit, QPlainTextEdit {{
        padding: 10px 12px;
        font-size: 10.5pt;
    }}
    QTextEdit:hover, QPlainTextEdit:hover, QLineEdit:hover, QListWidget:hover,
    QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {c['border_strong']}; }}
    QTextEdit:focus, QPlainTextEdit:focus, QLineEdit:focus, QListWidget:focus,
    QTreeWidget:focus, QTableWidget:focus, QComboBox:focus, QSpinBox:focus,
    QDoubleSpinBox:focus {{ border: 1.5px solid {c['focus']}; }}
    QTextEdit:disabled, QPlainTextEdit:disabled, QLineEdit:disabled, QListWidget:disabled,
    QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
        color: {c['text_muted']};
        background: {c['window']};
        border-color: {c['divider']};
    }}

    QListWidget::item, QTreeWidget::item {{
        color: {c['text_secondary']};
        padding: 9px 10px;
        margin: 1px 0;
        border: none;
        border-bottom: 1px solid {c['divider']};
        border-radius: {r['small']}px;
    }}
    QListWidget#queueList::item {{
        padding: 2px 4px;
        margin: 1px 0;
        border-bottom: 1px solid {c['divider']};
    }}
    QListWidget::item:hover, QTreeWidget::item:hover {{
        background: {c['surface_raised']};
        color: {c['text']};
    }}
    QListWidget::item:selected, QTreeWidget::item:selected {{
        background: {c['accent_soft']};
        color: {c['text']};
        border-left: 3px solid {c['accent']};
    }}

    QComboBox {{ padding-right: 28px; min-height: 20px; }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        border: none;
        width: 26px;
    }}
    QComboBox::down-arrow {{ image: url("{combo_arrow}"); width: 9px; height: 6px; }}
    QComboBox::down-arrow:disabled {{ image: url("{combo_arrow_disabled}"); width: 9px; height: 6px; }}
    QComboBox QAbstractItemView {{
        color: {c['text']};
        background: {c['surface_raised']};
        border: 1px solid {c['border_strong']};
        border-radius: {r['medium']}px;
        padding: 4px;
        outline: 0;
        selection-background-color: {c['selection']};
        selection-color: {c['selection_text']};
    }}

    QSpinBox, QDoubleSpinBox {{ padding-right: 28px; min-height: 20px; }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
        image: url("{spin_up_arrow}");
        width: 9px;
        height: 6px;
    }}
    QSpinBox::up-arrow:disabled, QDoubleSpinBox::up-arrow:disabled {{
        image: url("{spin_up_arrow_disabled}");
        width: 9px;
        height: 6px;
    }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
        image: url("{spin_down_arrow}");
        width: 9px;
        height: 6px;
    }}
    QSpinBox::down-arrow:disabled, QDoubleSpinBox::down-arrow:disabled {{
        image: url("{spin_down_arrow_disabled}");
        width: 9px;
        height: 6px;
    }}
    QSpinBox::up-button, QSpinBox::down-button,
    QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: padding;
        width: 22px;
        background: transparent;
        border-left: 1px solid {c['divider']};
    }}
    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-position: top right;
        border-top-right-radius: {r['small']}px;
        border-bottom: 1px solid {c['divider']};
    }}
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-position: bottom right;
        border-bottom-right-radius: {r['small']}px;
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover,
    QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{
        background: {c['surface_hover']};
    }}

    QCheckBox, QRadioButton {{ color: {c['text_secondary']}; spacing: 8px; }}
    QCheckBox:hover, QRadioButton:hover {{ color: {c['text']}; }}
    QCheckBox:focus, QRadioButton:focus {{ color: {c['text']}; outline: 1px solid {c['focus']}; }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {c['text_disabled']}; }}

    QSlider::groove:horizontal {{ height: 4px; background: {c['surface_raised']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{
        width: 14px;
        margin: -5px 0;
        background: {slider_handle_bg};
        border: 2px solid {c['accent']};
        border-radius: 7px;
    }}
    QSlider::handle:horizontal:hover {{ background: {c['accent_hover']}; border-color: {c['accent_hover']}; }}

    /* Progress, scrolling and menus */
    QProgressBar, QProgressBar#dialogProgress {{
        min-height: 7px;
        max-height: 7px;
        color: transparent;
        background: {c['surface_raised']};
        border: none;
        border-radius: 4px;
        text-align: center;
    }}
    QProgressBar::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {c['accent']}, stop:1 {c['secondary']});
        border-radius: 4px;
    }}
    /* WordArc-style bottom activity strip */
    QFrame#activityBar {{
        background: {c['surface_alt']};
        border: 1px solid {c['border']};
        border-radius: 10px;
    }}
    QFrame#activityBar[failed="true"] {{
        border-color: {c['danger_border']};
    }}
    QLabel#activityTitle {{
        font-size: 9pt;
        font-weight: 600;
        color: {c['text']};
    }}
    QLabel#activityMeta {{
        font-size: 8.5pt;
        color: {c['text_secondary']};
    }}
    QProgressBar#activityProgress {{
        border: 0;
        border-radius: 4px;
        background: {c['surface_raised']};
        min-height: 7px;
        max-height: 7px;
    }}
    QProgressBar#activityProgress::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {c['accent']}, stop:1 {c['secondary']});
        border-radius: 4px;
    }}
    QPushButton#activityStopButton {{
        min-height: 24px;
        padding: 3px 10px;
        font-size: 8.5pt;
    }}
    QProgressBar#queueRowProgress {{
        border: 0;
        border-radius: 3px;
        background: {c['surface_raised']};
        min-height: 5px;
        max-height: 5px;
        margin-top: 2px;
    }}
    QProgressBar#queueRowProgress::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {c['accent']}, stop:1 {c['secondary']});
        border-radius: 3px;
    }}
    QWidget#queueRow {{
        background: transparent;
    }}
    QLabel#queueRowIcon {{
        font-size: 9pt;
        font-weight: 700;
    }}
    QLabel#queueRowIcon[state="pending"] {{ color: {c['text_secondary']}; }}
    QLabel#queueRowIcon[state="running"] {{ color: {c['info']}; }}
    QLabel#queueRowIcon[state="done"] {{ color: {c['success']}; }}
    QLabel#queueRowIcon[state="error"] {{ color: {c['danger']}; }}
    QLabel#queueRowIcon[state="cancelled"] {{ color: {c['warning']}; }}
    QLabel#queueRowName {{
        color: {c['text']};
        font-size: {ty['body']}pt;
    }}
    QLabel#queueRowMeta {{
        color: {c['text_secondary']};
        font-size: {ty['caption']}pt;
    }}
    QLabel#queueRowMeta[state="running"] {{ color: {c['text']}; font-weight: 600; }}
    QLabel#queueRowMeta[state="done"] {{ color: {c['success']}; }}
    QLabel#queueRowMeta[state="error"] {{ color: {c['danger']}; }}
    QLabel#queueRowMeta[state="cancelled"] {{ color: {c['warning']}; }}
    QPushButton#queueRowRemove {{
        background: transparent;
        border: none;
        border-radius: 4px;
        color: {c['text_muted']};
        font-size: 9pt;
        font-weight: 700;
        padding: 0;
        min-width: 18px;
        max-width: 18px;
        min-height: 18px;
        max-height: 18px;
    }}
    QPushButton#queueRowRemove:hover {{
        background: {c['danger_soft']};
        color: {c['danger']};
    }}
    QPushButton#queueRowRemove:disabled {{
        color: {c['text_disabled']};
    }}
    QScrollArea, QAbstractScrollArea::viewport {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
    QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
        background: {c['scrollbar']};
        border-radius: 3px;
        min-height: 28px;
        min-width: 28px;
    }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
        background: {c['scrollbar_hover']};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    QMenu {{
        color: {c['text']};
        background: {c['surface_raised']};
        border: 1px solid {c['border_strong']};
        border-radius: {r['medium']}px;
        padding: {s['xs']}px;
    }}
    QMenu::item {{ padding: 6px 22px 6px 10px; border-radius: {r['small']}px; }}
    QMenu::item:selected {{ background: {c['selection']}; color: {c['selection_text']}; }}
    QMenu::separator {{ height: 1px; background: {c['divider']}; margin: 4px 8px; }}

    /* Warnings, dialogs and status chrome */
    QFrame#voiceWarningPanel {{
        background: {c['warning_soft']};
        border: 1px solid {c['warning_border']};
        border-radius: {r['large']}px;
    }}
    QFrame#voiceWarningPanel QLabel {{ color: {c['warning']}; }}
    QFrame#voiceWarningPanel QLabel#warningTitle {{ font-weight: 700; }}
    QDialog#modelLoadDialog, QDialog#voiceGuideDialog, QDialog#synthesisDialog {{
        background: {c['window']};
    }}
    QFrame#sectionCard[context="dialogBody"], QWidget#dialogBody,
    QFrame#dialogDetails, QPlainTextEdit#dialogDetails {{
        color: {c['text_secondary']};
        background: {c['surface']};
        border: 1px solid {c['border']};
        border-radius: {r['large']}px;
    }}
    QFrame#dialogActions, QWidget#dialogActions {{ background: transparent; border: none; }}
    QMessageBox QLabel#qt_msgbox_label, QMessageBox QLabel#qt_msgbox_informativelabel {{
        color: {c['text']};
        min-width: 260px;
    }}
    QFrame#statusBar {{
        background: {c['surface']};
        border: none;
        border-top: 1px solid {c['divider']};
    }}
    QLabel#statusMessage {{ color: {c['text_secondary']}; font-size: {ty['caption']}pt; }}
    QStatusBar {{
        color: {c['text_muted']};
        background: {c['surface']};
        border-top: 1px solid {c['divider']};
        font-size: {ty['caption']}pt;
    }}
    QToolTip {{
        color: {c['text']};
        background: {c['surface_raised']};
        border: 1px solid {c['border_strong']};
        border-radius: {r['small']}px;
        padding: 5px 8px;
        font-size: {ty['caption']}pt;
    }}
    /* Transient save confirmation banner (WordArc SaveBanner pattern) */
    QFrame#saveBanner {{
        background: {c['success_soft']};
        border: 1px solid {c['success_border']};
        border-radius: {r['medium']}px;
    }}
    QLabel#saveBannerMark {{
        background: {c['success']};
        color: {c['window']};
        border-radius: 11px;
        font-weight: 700;
        font-size: 10pt;
    }}
    QLabel#saveBannerText {{
        color: {c['success']};
        font-weight: 600;
        font-size: {ty['body']}pt;
        background: transparent;
    }}
    /* Compact segmented mode/category switch & spec badges (Layout B) */
    QFrame#modeSwitch {{
        background: {c['surface_alt']};
        border: 1px solid {c['border']};
        border-radius: {r['medium']}px;
    }}
    QPushButton[modeTab="true"] {{
        background: transparent;
        color: {c['text_muted']};
        border: 1px solid transparent;
        border-radius: {r['small']}px;
        padding: 5px 12px;
        min-height: 20px;
        font-weight: 600;
    }}
    QPushButton[modeTab="true"]:hover {{
        color: {c['text']};
        background: {c['surface_raised']};
    }}
    QPushButton[modeTab="true"]:checked {{
        background: {c['accent']};
        color: {c['accent_text']};
        border-color: {c['accent_hover']};
    }}
    QLabel#specBadge {{
        background: {c['surface_alt']};
        color: {c['text_secondary']};
        border: 1px solid {c['border']};
        border-radius: 9px;
        padding: 2px 7px;
        font-size: {ty['badge']}pt;
        font-weight: 600;
    }}
    QLabel#specBadge[tone="lang"] {{
        background: {c['accent_soft']};
        color: {c['text']};
        border-color: {c['accent_border']};
    }}
    QLabel#specBadge[tone="metric"] {{
        background: {c['success_soft']};
        color: {c['success']};
        border-color: {c['success_border']};
    }}
    QLabel#specBadge[tone="ts"] {{
        background: {c['info_soft']};
        color: {c['info']};
        border-color: {c['info_border']};
    }}
    QLabel#specBadge[tone="warn"] {{
        background: {c['warning_soft']};
        color: {c['warning']};
        border-color: {c['warning_border']};
    }}

    /* Premium Studio DropZone, grouped sub-nav headings, and refined lists */
    QFrame#fileDropZone {{
        background: {c['surface_alt']};
        border: 1.5px dashed {c['border_strong']};
        border-radius: {r['large']}px;
    }}
    QFrame#fileDropZone:hover {{
        background: {c['surface_raised']};
        border-color: {c['accent_border']};
    }}
    QFrame#fileDropZone[dragActive="true"] {{
        background: {c['accent_soft']};
        border: 1.5px dashed {c['accent']};
    }}
    QLabel#dropZoneIcon {{
        background: {c['accent_soft']};
        border: 1px solid {c['accent_border']};
        border-radius: {r['medium']}px;
    }}
    QLabel#dropZoneTitle {{
        color: {c['text']};
        font-size: {ty['body']}pt;
        font-weight: 600;
    }}
    QLabel#dropZoneSubtitle {{
        color: {c['text_muted']};
        font-size: {ty['caption']}pt;
    }}
    QLabel#subNavGroup {{
        color: {c['accent_hover'] if t['name'] == 'dark' else c['accent']};
        background: {c['accent_soft']};
        border-left: 3px solid {c['accent']};
        border-radius: {r['small']}px;
        font-size: 7.5pt;
        font-weight: 700;
        letter-spacing: 0.9px;
        padding: 5px 10px;
        margin-top: 8px;
        margin-bottom: 2px;
    }}
    QFrame#toolResultBar {{
        background: {c['surface_alt']};
        border: 1px solid {c['divider']};
        border-radius: {r['medium']}px;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border: 1.5px solid {c['border_strong']};
        border-radius: 4px;
        background: {c['surface']};
    }}
    QCheckBox::indicator:hover {{
        border-color: {c['accent']};
    }}
    QCheckBox::indicator:checked {{
        background: {c['accent']};
        border-color: {c['accent']};
        image: url("{check_icon}");
    }}
    """


def _repolish(widget) -> None:
    try:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()
    except (AttributeError, RuntimeError):
        pass


def mark_muted(label, muted: bool = True) -> None:
    label.setProperty("muted", bool(muted))
    _repolish(label)


def mark_button(button, variant: str = "secondary") -> None:
    """Apply a semantic variant to a plain ``QPushButton``."""
    normalized = "destructive" if variant == "danger" else variant
    if normalized not in {"primary", "secondary", "ghost", "icon", "destructive"}:
        raise ValueError(f"Unknown button variant: {variant!r}")
    button.setProperty("variant", normalized)
    button.setProperty("buttonRole", normalized)
    # Transitional properties preserve older selectors and call sites.
    button.setProperty("primary", normalized == "primary")
    button.setProperty("danger", normalized == "destructive")
    _repolish(button)


def mark_primary(button) -> None:
    mark_button(button, "primary")


def mark_secondary(button) -> None:
    mark_button(button, "secondary")


def mark_ghost(button) -> None:
    mark_button(button, "ghost")


def mark_icon(button) -> None:
    mark_button(button, "icon")


def mark_danger(button) -> None:
    mark_button(button, "destructive")


mark_destructive = mark_danger


def mark_busy(button, busy: bool = True) -> None:
    button.setProperty("busy", bool(busy))
    _repolish(button)


__all__ = [
    "ACCENT",
    "ACCENT_SECONDARY",
    "DARK_THEME_TOKENS",
    "LIGHT_THEME_TOKENS",
    "THEME_TOKENS",
    "action_icon",
    "application_icon",
    "apply_application_theme",
    "apply_icon",
    "asset_path",
    "button_icon",
    "current_theme",
    "mark_busy",
    "mark_button",
    "mark_danger",
    "mark_destructive",
    "mark_ghost",
    "mark_icon",
    "mark_muted",
    "mark_primary",
    "mark_secondary",
    "menu_icon",
    "navigation_icon",
    "resolve_theme",
    "theme_tokens",
    "ui_icon",
]