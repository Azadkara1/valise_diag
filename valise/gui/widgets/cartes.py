"""Cartes : conteneur générique et carte de mesure."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from ..theme import set_property


def make_label(text: str = "", role: str | None = None, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    if role:
        label.setProperty("role", role)
    label.setWordWrap(wrap)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


class Card(QFrame):
    """Zone arrondie avec un titre optionnel ; le contenu s'ajoute dans `body`."""

    def __init__(self, title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 18, 20, 18)
        self.body.setSpacing(10)
        self.title_label: QLabel | None = None
        if title:
            self.title_label = make_label(title, "cardtitle")
            self.body.addWidget(self.title_label)

    def set_level(self, level: str) -> None:
        """'warn' / 'error' colore la bordure ; '' la remet par défaut."""
        set_property(self, "level", level)


class MetricCard(Card):
    """Une mesure en direct : libellé, grande valeur, unité."""

    def __init__(self, key: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent=parent)
        self.key = key
        self.body.setSpacing(2)
        self.label = make_label(label, "metric-label")
        self.value = make_label("-", "metric-value")
        self.unit = make_label("", "metric-unit")
        self.body.addWidget(self.label)
        self.body.addWidget(self.value)
        self.body.addWidget(self.unit)

    def set_reading(self, text: str) -> None:
        """'2105 rpm' -> valeur '2105', unité 'rpm' ; tout autre texte est affiché tel quel."""
        number, _, unit = text.partition(" ")
        try:
            float(number)
        except ValueError:
            self.value.setText(text)
            self.unit.setText("")
            return
        self.value.setText(number)
        self.unit.setText(unit)
