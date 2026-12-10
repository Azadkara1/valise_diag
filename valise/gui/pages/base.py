"""Classe de base des pages."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..state import AppState
from ..widgets.cartes import make_label


class Page(QWidget):
    title = ""
    subtitle = ""

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 24)
        outer.setSpacing(14)
        outer.addWidget(make_label(self.title, "title"))
        if self.subtitle:
            outer.addWidget(make_label(self.subtitle, "subtitle", wrap=True))
        self.content = QVBoxLayout()
        self.content.setSpacing(14)
        outer.addLayout(self.content, 1)

    def on_show(self) -> None:
        """Appelé quand la page devient visible."""

    def on_hide(self) -> None:
        """Appelé quand on quitte la page."""
