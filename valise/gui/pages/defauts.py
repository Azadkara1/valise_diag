"""Défauts : lecture des DTC, détail + freeze frame, effacement avec confirmation."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QHeaderView,
)

from ... import dtc
from ...connection import PID_LABELS_FR
from .. import workers
from ..state import AppState
from ..widgets.cartes import Card, make_label
from .base import Page

KIND_FR = {"stored": "Stocké", "pending": "En attente", "permanent": "Permanent"}


def _table(headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.setShowGrid(False)
    table.setWordWrap(True)
    return table


class ClearDialog(QDialog):
    """Avertissement + saisie obligatoire du mot EFFACER."""

    def __init__(self, codes: list[str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Effacer les codes défaut")
        self.setModal(True)
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)

        layout.addWidget(make_label("Effacer les codes défaut ?", "title"))
        warning = Card()
        warning.set_level("error")
        warning.body.addWidget(make_label(dtc.CLEAR_WARNING, "error", wrap=True))
        layout.addWidget(warning)
        layout.addWidget(make_label("Codes concernés : " + (", ".join(codes) or "aucun"), None, wrap=True))
        layout.addWidget(make_label(
            "Les codes et la freeze frame sont d'abord sauvegardés dans l'historique.", "muted", wrap=True))
        layout.addWidget(make_label(f"Pour confirmer, tapez {dtc.CLEAR_CONFIRM_WORD} :", None))

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(dtc.CLEAR_CONFIRM_WORD)
        layout.addWidget(self.edit)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Annuler")
        self.cancel_button.setProperty("size", "big")
        self.confirm_button = QPushButton("Effacer les codes")
        self.confirm_button.setProperty("role", "danger")
        self.confirm_button.setProperty("size", "big")
        self.confirm_button.setEnabled(False)
        self.confirm_button.setAutoDefault(False)
        self.cancel_button.setAutoDefault(False)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.confirm_button)
        layout.addLayout(buttons)

        self.edit.textChanged.connect(self._on_text)
        self.edit.returnPressed.connect(self._on_return)
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self.accept)

    def _on_text(self, text: str) -> None:
        # Mot exact, sensible à la casse (comme la CLI).
        self.confirm_button.setEnabled(text.strip() == dtc.CLEAR_CONFIRM_WORD)

    def _on_return(self) -> None:
        if self.confirm_button.isEnabled():
            self.accept()


class DefautsPage(Page):
    title = "Défauts"
    subtitle = "Lisez les codes défaut enregistrés par la voiture, puis effacez-les si nécessaire."

    def __init__(self, state: AppState) -> None:
        super().__init__(state)
        self._result: dtc.ScanResult | None = None
        self._rows: list[dtc.DtcEntry] = []

        buttons = QHBoxLayout()
        self.read_button = QPushButton("Lire les défauts")
        self.read_button.setProperty("role", "primary")
        self.read_button.setProperty("size", "big")
        self.clear_button = QPushButton("Effacer les codes")
        self.clear_button.setProperty("role", "danger")
        self.clear_button.setProperty("size", "big")
        buttons.addWidget(self.read_button)
        buttons.addWidget(self.clear_button)
        buttons.addStretch(1)
        self.content.addLayout(buttons)

        self.summary = make_label("Aucune lecture pour l'instant.", "muted", wrap=True)
        self.content.addWidget(self.summary)

        body = QHBoxLayout()
        body.setSpacing(14)
        self.table = _table(["Code", "Libellé", "Type"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        body.addWidget(self.table, 5)

        self.detail = Card("Détail")
        self.detail_code = make_label("", "cardtitle")
        self.detail_label = make_label("Sélectionnez un code pour voir son détail.", None, wrap=True)
        self.detail_type = make_label("", "muted")
        self.detail.body.addWidget(self.detail_code)
        self.detail.body.addWidget(self.detail_label)
        self.detail.body.addWidget(self.detail_type)
        self.freeze_title = make_label("Freeze frame", "cardtitle")
        self.freeze_note = make_label("", "muted", wrap=True)
        self.freeze_table = _table(["Paramètre", "Valeur"])
        self.freeze_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.freeze_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.detail.body.addWidget(self.freeze_title)
        self.detail.body.addWidget(self.freeze_note)
        self.detail.body.addWidget(self.freeze_table, 1)
        self.freeze_title.hide()
        self.freeze_note.hide()
        self.freeze_table.hide()
        body.addWidget(self.detail, 4)
        self.content.addLayout(body, 1)

        self.read_button.clicked.connect(self.read_defects)
        self.clear_button.clicked.connect(self.ask_clear)
        self.table.itemSelectionChanged.connect(self._on_selection)
        for signal in (state.connection_changed, state.vehicle_changed, state.busy_changed):
            signal.connect(self.refresh_buttons)
        state.connection_changed.connect(self._on_connection_changed)
        self.refresh_buttons()

    # -- boutons ---------------------------------------------------------------

    def refresh_buttons(self, *_args) -> None:
        s = self.state
        can = s.ready and not s.busy
        self.read_button.setEnabled(can)
        self.clear_button.setEnabled(can and self._result is not None and bool(self._result.clearable_codes))
        tip = "" if s.ready else "Connectez-vous et choisissez un véhicule sur l'accueil."
        self.read_button.setToolTip(tip)

    def _on_connection_changed(self) -> None:
        if not self.state.connected:
            self._result = None
            self._fill_table(None)
            self.summary.setText("Aucune lecture pour l'instant.")
            self.refresh_buttons()

    # -- lecture -----------------------------------------------------------------

    def read_defects(self) -> None:
        s = self.state
        if not s.connected:
            s.message.emit("error", "Connectez-vous d'abord à la voiture (page Accueil).")
            return
        if s.profile is None:
            s.message.emit("error", "Choisissez d'abord un véhicule (page Accueil).")
            return
        backend, db_path, profile = s.backend, s.db_path, s.profile
        self.summary.setText("Lecture en cours...")
        s.run(lambda: workers.op_scan(backend, db_path, profile), self._on_scan, self._on_error)

    def _on_error(self, text: str) -> None:
        self.summary.setText("La lecture a échoué.")
        self.state.message.emit("error", text)

    def _on_scan(self, result: dtc.ScanResult) -> None:
        self._result = result
        if result.vin:
            self.state.set_read_vin(result.vin)
        self._fill_table(result)
        stamp = datetime.now().strftime("%H:%M:%S")
        count = len(result.entries)
        text = "Aucun code défaut." if count == 0 else (
            f"{count} code défaut lu." if count == 1 else f"{count} codes défaut lus.")
        notes = []
        if not result.pending_available:
            notes.append("codes en attente non disponibles")
        if not result.permanent_available:
            notes.append("codes permanents non disponibles")
        extra = f" ({', '.join(notes)})" if notes else ""
        self.summary.setText(f"Dernière lecture à {stamp} : {text}{extra}")
        self.state.history_changed.emit()
        self.refresh_buttons()

    def _fill_table(self, result: dtc.ScanResult | None) -> None:
        self._rows = list(result.entries) if result else []
        self.table.setRowCount(len(self._rows))
        for row, entry in enumerate(self._rows):
            for col, text in enumerate((entry.code, entry.label, KIND_FR.get(entry.kind, entry.kind))):
                self.table.setItem(row, col, QTableWidgetItem(text))
        self.table.resizeRowsToContents()
        if self._rows:
            self.table.selectRow(0)
        self._on_selection()  # le signal ne part pas si la sélection n'a pas changé

    # -- détail ----------------------------------------------------------------

    def _on_selection(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self._show_detail(rows[0].row() if rows else None)

    def _show_detail(self, row: int | None) -> None:
        self.freeze_table.setRowCount(0)
        if row is None or row >= len(self._rows) or self._result is None:
            self.detail_code.setText("")
            self.detail_label.setText(
                "Aucun code défaut." if self._result is not None and not self._rows
                else "Sélectionnez un code pour voir son détail.")
            self.detail_type.setText("")
            for w in (self.freeze_title, self.freeze_note, self.freeze_table):
                w.hide()
            return
        entry = self._rows[row]
        self.detail_code.setText(entry.code)
        self.detail_label.setText(entry.label)
        self.detail_type.setText(f"Type : {KIND_FR.get(entry.kind, entry.kind).lower()}")
        self.freeze_title.show()
        freeze = self._result.freeze_frame
        if freeze is not None and freeze.dtc == entry.code:
            self.freeze_note.hide()
            self.freeze_table.show()
            self.freeze_table.setRowCount(len(freeze.values))
            for r, (pid, value) in enumerate(freeze.values.items()):
                self.freeze_table.setItem(r, 0, QTableWidgetItem(PID_LABELS_FR.get(pid, pid)))
                self.freeze_table.setItem(r, 1, QTableWidgetItem(value))
            self.freeze_table.resizeRowsToContents()
        else:
            self.freeze_table.hide()
            self.freeze_note.show()
            self.freeze_note.setText(
                "Pas de freeze frame pour ce code : la voiture n'en conserve qu'une, "
                "liée au code qui l'a déclenchée."
            )

    # -- effacement ------------------------------------------------------------

    def ask_clear(self) -> None:
        s = self.state
        if self._result is None or not self._result.clearable_codes:
            s.message.emit("info", "Aucun code à effacer : lisez d'abord les défauts.")
            return
        dialog = ClearDialog(self._result.clearable_codes, self)
        if dialog.exec() != QDialog.Accepted:
            s.message.emit("info", "Effacement annulé. Rien n'a été modifié.")
            return
        self._do_clear()

    def _do_clear(self) -> None:
        s = self.state
        if not s.ready:
            s.message.emit("error", "Connexion perdue : effacement impossible.")
            return
        backend, db_path, profile = s.backend, s.db_path, s.profile
        self.summary.setText("Sauvegarde puis effacement en cours...")
        s.run(lambda: workers.op_clear(backend, db_path, profile), self._on_cleared, self._on_error)

    def _on_cleared(self, report: workers.ClearReport) -> None:
        s = self.state
        outcome = report.outcome
        if outcome is None:
            s.message.emit("info", "Aucun code stocké ni en attente : rien à effacer.")
        else:
            permanent = ""
            if outcome.permanent:
                permanent = (" Codes permanents toujours présents (normal, ils ne s'effacent pas) : "
                             + ", ".join(outcome.permanent) + ".")
            if outcome.success:
                s.message.emit("ok", "Codes effacés. Les codes et la freeze frame ont été sauvegardés "
                                     "dans l'historique." + permanent)
            elif outcome.accepted:
                s.message.emit(
                    "warn",
                    "La voiture a accepté la commande mais il reste des codes : "
                    + ", ".join(outcome.remaining)
                    + ". Contact mis et moteur à l'arrêt ? Certains calculateurs refusent l'effacement "
                      "moteur tournant." + permanent,
                )
            else:
                s.message.emit("error", "La voiture n'a pas acquitté la commande d'effacement." + permanent)
        s.history_changed.emit()
        self.read_defects()  # relecture de contrôle
