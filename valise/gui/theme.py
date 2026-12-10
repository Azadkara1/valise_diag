"""Thème sombre (QSS)."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

BG = "#14171c"
SURFACE = "#1c2027"
SURFACE_ALT = "#242a33"
BORDER = "#2f3643"
TEXT = "#e6e9ee"
MUTED = "#9aa4b2"
ACCENT = "#3d8bfd"
ACCENT_HOVER = "#5a9dff"
OK = "#2fb26b"
WARN = "#f0a020"
ERROR = "#e5484d"
INFO = "#3d8bfd"

LEVEL_COLORS = {"ok": OK, "warn": WARN, "error": ERROR, "info": INFO, "neutral": MUTED}

STYLESHEET = f"""
* {{
    font-family: "Segoe UI", "Inter", "Helvetica Neue", sans-serif;
    font-size: 14px;
    color: {TEXT};
}}
QMainWindow, QDialog, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{
    background: {BG};
}}
QWidget#page {{ background: {BG}; }}

/* barre latérale */
QFrame#sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
QLabel#appname {{ font-size: 18px; font-weight: 600; padding: 4px 8px 12px 8px; }}
QPushButton[role="nav"] {{
    text-align: left; padding: 14px 16px; border: none; border-radius: 8px;
    background: transparent; font-size: 15px; min-width: 190px;
}}
QPushButton[role="nav"]:hover {{ background: {SURFACE_ALT}; }}
QPushButton[role="nav"]:checked {{ background: {ACCENT}; color: white; font-weight: 600; }}

/* bandeau d'état */
QFrame#banner {{ background: {SURFACE}; border-bottom: 1px solid {BORDER}; }}
QLabel[role="banner-key"] {{ color: {MUTED}; font-size: 12px; }}
QLabel[role="banner-value"] {{ font-size: 15px; font-weight: 600; }}

/* barre de message */
QFrame#messagebar {{ border-radius: 8px; margin: 10px 20px 0 20px; }}
QFrame#messagebar[level="error"] {{ background: rgba(229,72,77,0.18); border: 1px solid {ERROR}; }}
QFrame#messagebar[level="warn"] {{ background: rgba(240,160,32,0.18); border: 1px solid {WARN}; }}
QFrame#messagebar[level="info"] {{ background: rgba(61,139,253,0.18); border: 1px solid {INFO}; }}
QFrame#messagebar[level="ok"] {{ background: rgba(47,178,107,0.18); border: 1px solid {OK}; }}
QPushButton#messageclose {{ border: none; background: transparent; padding: 2px 10px; font-size: 16px; }}

/* cartes */
QFrame#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#card[level="warn"] {{ border: 1px solid {WARN}; }}
QFrame#card[level="error"] {{ border: 1px solid {ERROR}; }}
QLabel[role="title"] {{ font-size: 22px; font-weight: 600; }}
QLabel[role="subtitle"] {{ color: {MUTED}; }}
QLabel[role="cardtitle"] {{ font-size: 16px; font-weight: 600; }}
QLabel[role="muted"] {{ color: {MUTED}; }}
QLabel[role="metric-label"] {{ color: {MUTED}; font-size: 13px; }}
QLabel[role="metric-value"] {{ font-size: 34px; font-weight: 600; }}
QLabel[role="metric-unit"] {{ color: {MUTED}; font-size: 16px; }}
QLabel[role="warn"] {{ color: {WARN}; font-weight: 600; }}
QLabel[role="error"] {{ color: {ERROR}; font-weight: 600; }}
QLabel[role="ok"] {{ color: {OK}; font-weight: 600; }}

/* badges */
QLabel#badge {{ border-radius: 10px; padding: 3px 12px; font-size: 12px; font-weight: 700; }}
QLabel#badge[level="ok"] {{ background: rgba(47,178,107,0.22); color: {OK}; border: 1px solid {OK}; }}
QLabel#badge[level="warn"] {{ background: rgba(240,160,32,0.22); color: {WARN}; border: 1px solid {WARN}; }}
QLabel#badge[level="error"] {{ background: rgba(229,72,77,0.22); color: {ERROR}; border: 1px solid {ERROR}; }}
QLabel#badge[level="info"] {{ background: rgba(61,139,253,0.22); color: {INFO}; border: 1px solid {INFO}; }}
QLabel#badge[level="neutral"] {{ background: {SURFACE_ALT}; color: {MUTED}; border: 1px solid {BORDER}; }}

/* boutons */
QPushButton {{
    background: {SURFACE_ALT}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 10px 20px; min-height: 22px; font-size: 14px;
}}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #5d6673; background: {SURFACE}; border-color: {BORDER}; }}
QPushButton[role="primary"] {{ background: {ACCENT}; border-color: {ACCENT}; color: white; font-weight: 600; }}
QPushButton[role="primary"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[role="primary"]:disabled {{ background: #2a3a55; border-color: #2a3a55; color: #7d8ba3; }}
QPushButton[role="danger"] {{ background: {ERROR}; border-color: {ERROR}; color: white; font-weight: 600; }}
QPushButton[role="danger"]:hover {{ background: #ee6a6e; }}
QPushButton[role="danger"]:disabled {{ background: #4a2a2c; border-color: #4a2a2c; color: #8d7072; }}
QPushButton[size="big"] {{ padding: 14px 28px; font-size: 15px; min-height: 28px; }}

/* champs */
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {BG}; border: 1px solid {BORDER}; border-radius: 8px; padding: 9px 12px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QLineEdit#vin {{ font-family: Consolas, "Cascadia Mono", monospace; font-size: 18px; letter-spacing: 2px; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_ALT}; border: 1px solid {BORDER}; selection-background-color: {ACCENT};
}}

/* cases à cocher */
QCheckBox {{ spacing: 10px; }}
QCheckBox::indicator {{
    width: 18px; height: 18px; border: 2px solid {MUTED}; border-radius: 5px; background: {BG};
}}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

/* onglets */
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 8px; top: -1px; }}
QTabBar::tab {{
    background: {SURFACE}; border: 1px solid {BORDER}; padding: 9px 22px; margin-right: 4px;
    border-top-left-radius: 8px; border-top-right-radius: 8px; color: {MUTED};
}}
QTabBar::tab:selected {{ background: {SURFACE_ALT}; color: {TEXT}; font-weight: 600; }}

/* tableaux */
QTableWidget {{
    background: {SURFACE}; alternate-background-color: {SURFACE_ALT}; border: 1px solid {BORDER};
    border-radius: 10px; gridline-color: transparent; selection-background-color: {ACCENT};
    selection-color: white;
}}
QTableWidget::item {{ padding: 8px; }}
QHeaderView::section {{
    background: {SURFACE_ALT}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 8px; font-weight: 600;
}}
QTableCornerButton::section {{ background: {SURFACE_ALT}; border: none; }}

QScrollBar:vertical {{ background: {BG}; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 6px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QToolTip {{ background: {SURFACE_ALT}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""


def apply_theme(app: QApplication) -> None:
    """Applique le thème sombre (une seule fois par application : le re-polish est coûteux)."""
    if app.property("valise_theme_applied"):
        return
    app.setProperty("valise_theme_applied", True)
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(BG))
    palette.setColor(QPalette.WindowText, QColor(TEXT))
    palette.setColor(QPalette.Base, QColor(SURFACE))
    palette.setColor(QPalette.AlternateBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.Text, QColor(TEXT))
    palette.setColor(QPalette.Button, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.HighlightedText, QColor("white"))
    palette.setColor(QPalette.PlaceholderText, QColor(MUTED))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)


def set_property(widget: QWidget, name: str, value: str) -> None:
    """Change une propriété dynamique utilisée par le QSS et force le rafraîchissement du style."""
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
