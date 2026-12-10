"""Données live : cartes rafraîchies environ 1 fois par seconde, PID supportés seulement."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QPushButton, QWidget

from ...connection import LIVE_PIDS
from .. import workers
from ..state import AppState
from ..widgets.cartes import MetricCard, make_label
from .base import Page

REFRESH_MS = 1000
COLUMNS = 3


class LivePage(Page):
    title = "Données live"
    subtitle = "Mesures du moteur en direct. Seules les mesures fournies par la voiture sont affichées."

    def __init__(self, state: AppState) -> None:
        super().__init__(state)
        self._running = False
        self._inflight = False
        self._names: list[str] = []
        self._cards: dict[str, MetricCard] = {}

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Démarrer")
        self.start_button.setProperty("role", "primary")
        self.start_button.setProperty("size", "big")
        self.stop_button = QPushButton("Arrêter")
        self.stop_button.setProperty("size", "big")
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        buttons.addStretch(1)
        self.content.addLayout(buttons)

        self.status = make_label("Connectez-vous à la voiture pour afficher les données.", "muted", wrap=True)
        self.content.addWidget(self.status)

        self.grid_host = QWidget()
        self.grid_host.setObjectName("page")
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.content.addWidget(self.grid_host)
        self.content.addStretch(1)

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self._tick)

        self.start_button.clicked.connect(self.start)
        self.stop_button.clicked.connect(self.stop)
        state.connection_changed.connect(self._on_connection_changed)
        self._update_buttons()

    # -- cycle de vie ----------------------------------------------------------

    def on_hide(self) -> None:
        self.stop()  # on ne laisse pas tourner l'interrogation du dongle en arrière-plan

    def _on_connection_changed(self) -> None:
        if not self.state.connected:
            self.stop()
            self._clear_cards()
            self.status.setText("Connectez-vous à la voiture pour afficher les données.")
        self._update_buttons()

    def _update_buttons(self) -> None:
        self.start_button.setEnabled(self.state.connected and not self._running)
        self.stop_button.setEnabled(self._running)

    # -- démarrage / arrêt -----------------------------------------------------

    def start(self) -> None:
        s = self.state
        if not s.connected or self._running:
            return
        backend = s.backend
        self._running = True
        self._update_buttons()
        self.status.setText("Recherche des mesures disponibles...")
        s.run(lambda: workers.op_supported_pids(backend, list(LIVE_PIDS)), self._on_supported, self._on_error)

    def stop(self) -> None:
        self.timer.stop()
        was_running = self._running
        self._running = False
        self._inflight = False
        if was_running and self.state.connected:
            self.status.setText("Affichage arrêté.")
        self._update_buttons()

    def _on_supported(self, names: list[str]) -> None:
        if not self._running:  # arrêté pendant la recherche
            return
        if not names:
            self.stop()
            self.status.setText("Cette voiture ne fournit aucune des mesures proposées.")
            return
        self._names = names
        self._build_cards(names)
        self.status.setText("Mesures en direct (actualisation chaque seconde).")
        self.timer.start()
        self._tick()

    def _build_cards(self, names: list[str]) -> None:
        self._clear_cards()
        for i, name in enumerate(names):
            card = MetricCard(name, LIVE_PIDS.get(name, name))
            self._cards[name] = card
            self.grid.addWidget(card, i // COLUMNS, i % COLUMNS)

    def _clear_cards(self) -> None:
        for card in self._cards.values():
            self.grid.removeWidget(card)
            card.deleteLater()
        self._cards.clear()

    # -- relevés -----------------------------------------------------------------

    def _tick(self) -> None:
        s = self.state
        if not self._running or self._inflight:
            return
        if not s.connected:
            self.stop()
            return
        backend, names = s.backend, list(self._names)
        self._inflight = True
        s.run(lambda: workers.op_read_live(backend, names), self._on_values, self._on_error)

    def _on_values(self, values: dict[str, str]) -> None:
        self._inflight = False
        for name, text in values.items():
            card = self._cards.get(name)
            if card is not None:
                card.set_reading(text)

    def _on_error(self, text: str) -> None:
        self._inflight = False
        self.stop()
        self.status.setText("La lecture en direct s'est arrêtée.")
        self.state.message.emit("error", text)
