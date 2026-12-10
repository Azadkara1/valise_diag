"""Badge de statut (pastille colorée)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from ..theme import set_property

LEVELS = ("ok", "warn", "error", "info", "neutral")


class StatusBadge(QLabel):
    def __init__(self, text: str = "", level: str = "neutral", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("badge")
        self.setAlignment(Qt.AlignCenter)
        self.set_status(text, level)

    def set_status(self, text: str, level: str = "neutral") -> None:
        if level not in LEVELS:
            raise ValueError(f"niveau de badge inconnu : {level}")
        self.setText(text)
        set_property(self, "level", level)

    @property
    def level(self) -> str:
        return self.property("level")
