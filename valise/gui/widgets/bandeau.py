"""Bandeau d'état (connexion, véhicule, VIN) et barre de messages."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..theme import set_property
from .badge import StatusBadge
from .cartes import make_label


class _Field(QWidget):
    def __init__(self, key: str) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(make_label(key, "banner-key"))
        self.value = make_label("-", "banner-value")
        layout.addWidget(self.value)


class StatusBanner(QFrame):
    """Haut de fenêtre : état de la connexion, véhicule, VIN."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("banner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 12, 24, 12)
        layout.setSpacing(32)

        conn = QVBoxLayout()
        conn.setSpacing(2)
        conn.addWidget(make_label("Connexion", "banner-key"))
        self.connection = StatusBadge("Non connecté", "neutral")
        conn.addWidget(self.connection)
        layout.addLayout(conn)

        self.vehicle = _Field("Véhicule")
        self.vin = _Field("VIN")
        layout.addWidget(self.vehicle)
        layout.addWidget(self.vin)
        layout.addStretch(1)

    def set_connection(self, text: str, level: str) -> None:
        self.connection.set_status(text, level)

    def set_vehicle(self, text: str) -> None:
        self.vehicle.value.setText(text)

    def set_vin(self, text: str) -> None:
        self.vin.value.setText(text)


class MessageBar(QFrame):
    """Bandeau de message lisible (erreur, avertissement, information, succès)."""

    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("messagebar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 6, 10)
        self.text = QLabel()
        self.text.setWordWrap(True)
        layout.addWidget(self.text, 1)
        close = QPushButton("x")
        close.setObjectName("messageclose")
        close.setToolTip("Fermer ce message")
        close.clicked.connect(self.clear)
        layout.addWidget(close)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.clear)
        self.level = ""
        self.hide()

    def show_message(self, level: str, text: str) -> None:
        """level : 'error' | 'warn' | 'info' | 'ok'. Les messages « ok » et « info » disparaissent seuls."""
        self.level = level
        self.text.setText(text)
        set_property(self, "level", level)
        self.show()
        self._timer.stop()
        if level in ("ok", "info"):
            self._timer.start(10_000)

    def clear(self) -> None:
        self._timer.stop()
        self.level = ""
        self.text.setText("")
        self.hide()
        self.dismissed.emit()
