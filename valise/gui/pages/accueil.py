"""Accueil : connexion, choix du véhicule, saisie / lecture du VIN."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ... import vin as vinlib
from ..state import AppState
from ..theme import set_property
from ..widgets.badge import StatusBadge
from ..widgets.cartes import Card, make_label
from .base import Page

DONGLE_LABEL = "Dongle ELM327 (détection automatique)"
SIM_CHOICES = [
    ("Simulation : aucun défaut", "aucun défaut"),
    ("Simulation : P0420", "P0420"),
    ("Simulation : P0171 + P0300", "P0171 + P0300"),
]


def _button(text: str, role: str | None = None, big: bool = True) -> QPushButton:
    button = QPushButton(text)
    if role:
        button.setProperty("role", role)
    if big:
        button.setProperty("size", "big")
    return button


class AccueilPage(Page):
    title = "Accueil"
    subtitle = "Connectez la voiture, choisissez le véhicule et vérifiez son VIN."

    def __init__(self, state: AppState) -> None:
        super().__init__(state)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("page")
        column = QVBoxLayout(inner)
        column.setContentsMargins(0, 0, 8, 0)
        column.setSpacing(14)
        scroll.setWidget(inner)
        self.content.addWidget(scroll)

        # -- 1. connexion
        card = Card("1. Connexion")
        row = QHBoxLayout()
        self.source = QComboBox()
        self.source.addItem(DONGLE_LABEL, None)
        for label, scenario in SIM_CHOICES:
            self.source.addItem(label, scenario)
        if state.sim is not None and state.sim not in {s for _l, s in SIM_CHOICES}:
            self.source.addItem(f"Simulation : {state.sim}", state.sim)
        row.addWidget(self.source, 1)
        self.connect_button = _button("Se connecter", "primary")
        row.addWidget(self.connect_button)
        card.body.addLayout(row)
        self.connection_badge = StatusBadge("Non connecté", "neutral")
        card.body.addWidget(self.connection_badge)
        column.addWidget(card)

        # -- 2. véhicule
        card = Card("2. Véhicule")
        self.profile = QComboBox()
        self.profile.setPlaceholderText("Choisir un véhicule...")
        for p in state.profiles:
            self.profile.addItem(p.nom, p.id)
        self.profile.setCurrentIndex(-1)
        card.body.addWidget(self.profile)
        self.profile_info = make_label("", "muted", wrap=True)
        card.body.addWidget(self.profile_info)
        column.addWidget(card)

        # -- 3. VIN
        card = Card("3. Numéro d'identification (VIN)")
        card.body.addWidget(make_label("17 caractères. Les lettres I, O et Q n'existent pas dans un VIN.",
                                       "muted", wrap=True))
        row = QHBoxLayout()
        self.vin_edit = QLineEdit()
        self.vin_edit.setObjectName("vin")
        self.vin_edit.setPlaceholderText("Saisir le VIN")
        row.addWidget(self.vin_edit, 1)
        self.read_button = _button("Lire le VIN depuis la voiture")
        row.addWidget(self.read_button)
        card.body.addLayout(row)
        self.vin_hint = make_label("", "warn", wrap=True)
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(lambda: self.vin_hint.setText(""))
        card.body.addWidget(self.vin_hint)
        self.vin_format = make_label("", None, wrap=True)
        self.vin_check = make_label("", "muted", wrap=True)
        self.vin_maker = make_label("", None, wrap=True)
        self.vin_year = make_label("", "muted", wrap=True)
        for label in (self.vin_format, self.vin_check, self.vin_maker, self.vin_year):
            card.body.addWidget(label)
        self.mismatch_card = Card()
        self.mismatch_card.set_level("warn")
        self.mismatch_text = make_label("", "warn", wrap=True)
        self.mismatch_card.body.addWidget(self.mismatch_text)
        card.body.addWidget(self.mismatch_card)
        self.save_button = _button("Enregistrer le véhicule", "primary")
        card.body.addWidget(self.save_button)
        column.addWidget(card)
        column.addStretch(1)

        # -- liaisons
        self.source.activated.connect(self._on_source)
        self.connect_button.clicked.connect(self._on_connect_clicked)
        self.profile.activated.connect(self._on_profile)
        self.vin_edit.textEdited.connect(self._on_vin_edited)
        self.read_button.clicked.connect(state.read_vin_from_car)
        self.save_button.clicked.connect(state.save_vehicle)
        for signal in (state.connection_changed, state.vehicle_changed, state.vin_changed,
                       state.busy_changed):
            signal.connect(self.refresh)
        self.refresh()

    # -- actions utilisateur -------------------------------------------------

    def _on_source(self, index: int) -> None:
        self.state.set_source(self.source.itemData(index))

    def _on_connect_clicked(self) -> None:
        if self.state.connected:
            self.state.disconnect()
        else:
            self.state.connect()

    def _on_profile(self, index: int) -> None:
        self.state.set_profile(self.profile.itemData(index))

    def _on_vin_edited(self, text: str) -> None:
        clean, dropped = vinlib.sanitize(text)
        if clean != text:
            self.vin_edit.setText(clean)
        if dropped:  # l'avertissement reste quelques secondes, même si on continue à taper
            self.vin_hint.setText("Les lettres I, O et Q n'existent pas dans un VIN : elles ont été ignorées.")
            self._hint_timer.start(5000)
        elif not clean:
            self.vin_hint.setText("")
        self.state.set_entered_vin(clean)

    # -- affichage -------------------------------------------------------------

    def refresh(self, *_args) -> None:
        s = self.state

        # connexion
        index = next((i for i in range(self.source.count()) if self.source.itemData(i) == s.sim), -1)
        if index >= 0 and self.source.currentIndex() != index:
            self.source.setCurrentIndex(index)
        text, level = s.connection_text()
        self.connection_badge.set_status(text, level)
        self.connect_button.setText("Se déconnecter" if s.connected else "Se connecter")
        set_property(self.connect_button, "role", "" if s.connected else "primary")
        self.connect_button.setEnabled(not s.connecting)
        self.source.setEnabled(not s.connecting)

        # véhicule
        index = self.profile.findData(s.profile.id) if s.profile else -1
        if self.profile.currentIndex() != index:
            self.profile.setCurrentIndex(index)
        if s.profile:
            p = s.profile
            self.profile_info.setText(
                f"Année : {p.annee_affichee}   |   Carburant : {p.carburant_affiche}\n"
                f"{p.notes}\nLimites de l'OBD-II pour ce véhicule : {p.limites_obd}"
            )
        else:
            self.profile_info.setText("")

        # VIN
        if self.vin_edit.text() != s.entered_vin:
            self.vin_edit.blockSignals(True)
            self.vin_edit.setText(s.entered_vin)
            self.vin_edit.blockSignals(False)
        self._refresh_vin_info()
        self.read_button.setEnabled(s.connected and not s.busy)
        self.save_button.setEnabled(s.profile is not None)
        self.mismatch_card.setVisible(s.vin_mismatch)
        if s.vin_mismatch:
            self.mismatch_text.setText(
                f"Attention : le VIN lu dans la voiture ({s.read_vin}) est différent du VIN saisi "
                f"({s.entered_vin}). Vérifiez que vous êtes connecté au bon véhicule."
            )

    def _refresh_vin_info(self) -> None:
        vin = self.state.entered_vin
        if not vin:
            self.vin_format.setText("Aucun VIN saisi (facultatif).")
            for label in (self.vin_check, self.vin_maker, self.vin_year):
                label.setText("")
            self.vin_format.setProperty("role", "muted")
            set_property(self.vin_format, "role", "muted")
            return
        info = vinlib.analyze(vin)
        if not info.format_ok:
            set_property(self.vin_format, "role", "warn")
            self.vin_format.setText(" ".join(info.errors))
            for label in (self.vin_check, self.vin_maker, self.vin_year):
                label.setText("")
            return
        set_property(self.vin_format, "role", "ok")
        self.vin_format.setText("Format correct.")
        if info.check_digit_ok:
            check = "conforme"
        else:
            check = f"non conforme (attendue : {info.expected_check_digit})"
        self.vin_check.setText(
            f"Clé de contrôle (position 9) : {check}. À titre informatif : elle n'est obligatoire "
            "qu'en Amérique du Nord, un VIN européen peut ne pas la respecter."
        )
        self.vin_maker.setText(f"Constructeur d'après le préfixe : {info.manufacturer}")
        self.vin_year.setText(f"Année d'après la 10e lettre (indicatif) : {info.year_text()}")
