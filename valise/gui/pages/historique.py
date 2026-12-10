"""Historique : sessions par véhicule, avec leurs codes."""

from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QHeaderView, QPlainTextEdit, QTableWidgetItem

from ...connection import PID_LABELS_FR
from ...db import SessionRecord
from ..state import AppState
from ..widgets.cartes import make_label
from .base import Page
from .defauts import KIND_FR, _table

COMMAND_FR = {"scan": "Lecture", "clear": "Effacement"}


def summarize(rec: SessionRecord) -> str:
    """Texte court des codes d'une session (colonne du tableau)."""
    codes = [code for _kind, code, _label in rec.dtcs]
    parts = [", ".join(codes)] if codes else ["Aucun code"]
    if rec.clear:
        parts.append("effacement réussi" if rec.clear["success"] else "effacement incomplet")
    return " - ".join(parts)


def describe(rec: SessionRecord) -> str:
    """Détail complet d'une session (zone de texte)."""
    lines = [
        f"Session {rec.id} - {COMMAND_FR.get(rec.command, rec.command)}",
        f"Date : {rec.started_at.replace('T', ' ')}",
        f"Source : {rec.source}",
        f"VIN lu dans la voiture : {rec.vin or 'non communiqué'}",
        "",
    ]
    if rec.dtcs:
        lines.append("Codes défaut :")
        lines += [f"  {code}  ({KIND_FR.get(kind, kind).lower()})  {label}" for kind, code, label in rec.dtcs]
    else:
        lines.append("Aucun code défaut.")
    for dtc_code, values in rec.freeze_frames:
        lines += ["", f"Freeze frame (déclenchée par {dtc_code or 'code inconnu'}) :"]
        lines += [f"  {PID_LABELS_FR.get(pid, pid)} : {value}" for pid, value in values.items()]
    if rec.clear:
        c = rec.clear
        lines += [
            "",
            f"Effacement : {'réussi' if c['success'] else 'incomplet ou refusé'} ({c['cleared_at'].replace('T', ' ')})",
            f"  Codes avant : {', '.join(c['codes_before']) or 'aucun'}",
            f"  Codes restants : {', '.join(c['remaining_after']) or 'aucun'}",
        ]
        if c["permanent_after"]:
            lines.append(f"  Codes permanents (non effaçables) : {', '.join(c['permanent_after'])}")
        if c["note"]:
            lines.append(f"  Remarque : {c['note']}")
    return "\n".join(lines)


class HistoriquePage(Page):
    title = "Historique"
    subtitle = "Toutes les lectures et tous les effacements, véhicule par véhicule."

    def __init__(self, state: AppState) -> None:
        super().__init__(state)
        self._records: list[SessionRecord] = []

        row = QHBoxLayout()
        row.addWidget(make_label("Véhicule :", None))
        self.vehicles = QComboBox()
        self.vehicles.setMinimumWidth(320)
        row.addWidget(self.vehicles)
        self.source_label = make_label("", "muted")
        row.addWidget(self.source_label)
        row.addStretch(1)
        self.content.addLayout(row)

        self.empty = make_label("", "muted", wrap=True)
        self.content.addWidget(self.empty)

        self.table = _table(["Session", "Date", "Opération", "Codes"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.content.addWidget(self.table, 2)

        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("Sélectionnez une session pour voir son détail.")
        self.content.addWidget(self.detail, 2)

        self.vehicles.activated.connect(lambda _i: self.reload_sessions())
        self.table.itemSelectionChanged.connect(self._on_selection)
        for signal in (state.history_changed, state.connection_changed, state.vehicle_changed):
            signal.connect(self.refresh)

    def on_show(self) -> None:
        self.refresh()

    # -- données ------------------------------------------------------------------

    def refresh(self, *_args) -> None:
        """Recharge la liste des véhicules (base de la source courante), puis les sessions."""
        s = self.state
        self.source_label.setText("Base : simulation" if s.is_sim else "Base : véhicules réels")
        previous = self.vehicles.currentData()
        wanted = s.profile.id if s.profile else previous
        self.vehicles.clear()
        vehicles = []
        if s.db_path.exists():
            with s.open_db() as db:
                vehicles = db.list_vehicles()
        for v in vehicles:
            label = v["name"] + (f"  (VIN {v['vin']})" if v["vin"] else "")
            self.vehicles.addItem(label, v["profile_id"])
        index = self.vehicles.findData(wanted)
        self.vehicles.setCurrentIndex(index if index >= 0 else (0 if vehicles else -1))
        self.reload_sessions()

    def reload_sessions(self) -> None:
        records: list[SessionRecord] = []
        profile_id = self.vehicles.currentData()
        if profile_id is not None and self.state.db_path.exists():
            with self.state.open_db() as db:
                vehicle = db.find_vehicle(profile_id)
                if vehicle:
                    records = list(reversed(db.history(vehicle["id"])))  # plus récent d'abord
        self._records = records
        self.table.setRowCount(len(records))
        for row, rec in enumerate(records):
            cells = (str(rec.id), rec.started_at[:16].replace("T", " "),
                     COMMAND_FR.get(rec.command, rec.command), summarize(rec))
            for col, text in enumerate(cells):
                self.table.setItem(row, col, QTableWidgetItem(text))
        self.table.resizeRowsToContents()
        self.detail.setPlainText("")
        self.empty.setText("" if records else "Aucune session enregistrée pour ce véhicule.")
        self.empty.setVisible(not records)
        if records:
            self.table.selectRow(0)
            self._on_selection()  # le signal ne part pas si la sélection n'a pas changé

    def _on_selection(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows and rows[0].row() < len(self._records):
            self.detail.setPlainText(describe(self._records[rows[0].row()]))
        else:
            self.detail.setPlainText("")
