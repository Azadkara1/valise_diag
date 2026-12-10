"""Fonctions constructeur (EXPÉRIMENTAL) : une carte par recette, et l'onglet Journal des trames.

Toute opération passe par `valise.ecu.session.EcuSession` ; les dialogues ci-dessous ne font que
recueillir les confirmations (checklist, « JE COMPRENDS », avertissement). Les garde-fous sont
re-vérifiés par le cœur : l'interface ne peut pas les contourner.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...ecu import recipe as recipe_mod
from ...ecu import safety
from ...ecu.recipe import LoadedRecipe, Recipe
from ...ecu.session import Checklist
from .. import workers
from ..state import AppState
from ..widgets.badge import StatusBadge
from ..widgets.cartes import Card, make_label
from .base import Page

ACTION_FR = {
    "lire_dtc": "lire les défauts",
    "effacer_dtc": "lire et effacer les défauts",
    "lire_param": "lire un paramètre",
    "ecrire_param": "modifier un paramètre",
}
STATE_BADGE = {
    recipe_mod.INCOMPLETE: ("INCOMPLÈTE", "neutral"),
    recipe_mod.REJECTED: ("REFUSÉE", "error"),
}
DRY_RUN_TEXT = "Essai à blanc : aucune écriture n'est envoyée au calculateur (recommandé pour un premier essai)"


def _button(text: str, role: str | None = None) -> QPushButton:
    button = QPushButton(text)
    if role:
        button.setProperty("role", role)
    return button


# --------------------------------------------------------------------------
# Dialogues
# --------------------------------------------------------------------------


class _Dialog(QDialog):
    def __init__(self, title: str, parent=None, width: int = 560) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(width)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(24, 22, 24, 22)
        self.layout_.setSpacing(12)

    def add_buttons(self, confirm_text: str, role: str = "primary") -> None:
        row = QHBoxLayout()
        row.addStretch(1)
        self.cancel_button = _button("Annuler")
        self.confirm_button = _button(confirm_text, role)
        self.cancel_button.setAutoDefault(False)
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.setEnabled(False)
        row.addWidget(self.cancel_button)
        row.addWidget(self.confirm_button)
        self.layout_.addLayout(row)
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self.accept)

    def add_phrase_field(self) -> QLineEdit:
        self.layout_.addWidget(make_label(f"Cette recette n'est pas vérifiée. Pour continuer, tapez "
                                          f"{safety.WRITE_PHRASE} :", "warn", wrap=True))
        edit = QLineEdit()
        edit.setPlaceholderText(safety.WRITE_PHRASE)
        self.layout_.addWidget(edit)
        return edit


class ChecklistDialog(_Dialog):
    """Étape 1 : conditions matérielles à cocher."""

    def __init__(self, parent=None) -> None:
        super().__init__("Avant de commencer", parent)
        self.layout_.addWidget(make_label("Avant de continuer", "title"))
        self.layout_.addWidget(make_label(
            "Une écriture interrompue (batterie faible, coupure du contact) peut laisser le calculateur "
            "dans un état incohérent. Vérifiez et cochez :", None, wrap=True))
        self.boxes: dict[str, QCheckBox] = {}
        for key, text in safety.CHECKLIST_ITEMS:
            box = QCheckBox(text)
            self.boxes[key] = box
            self.layout_.addWidget(box)
            box.toggled.connect(self._update)
        self.add_buttons("Continuer")

    def _update(self) -> None:
        self.confirm_button.setEnabled(all(b.isChecked() for b in self.boxes.values()))

    def checklist(self) -> Checklist:
        return Checklist(**{key: box.isChecked() for key, box in self.boxes.items()})


class WriteConfirmDialog(_Dialog):
    """Étapes 4 et 5 : affichage avant / après, saisie de « JE COMPRENDS » si NON VÉRIFIÉ."""

    def __init__(self, recipe: Recipe, plan, parent=None) -> None:
        restore = plan.kind == "restore"
        super().__init__("Restaurer la sauvegarde" if restore else "Confirmer l'écriture", parent)
        self.recipe = recipe
        self.layout_.addWidget(make_label("Restaurer la sauvegarde" if restore else "Confirmer l'écriture", "title"))
        self.layout_.addWidget(make_label(recipe.nom, "cardtitle", wrap=True))
        self.layout_.addWidget(make_label(
            f"Calculateur : {recipe.calculateur_nom}   |   identifiant : {plan.did.hex().upper()}", "muted"))
        before = Card()
        self.before_label = make_label(f"Valeur actuelle :  {recipe.describe_value(plan.value_before)}")
        self.after_label = make_label(
            f"{'Valeur sauvegardée' if restore else 'Nouvelle valeur'} :  {recipe.describe_value(plan.value_new)}",
            "cardtitle")
        before.body.addWidget(self.before_label)
        before.body.addWidget(self.after_label)
        self.layout_.addWidget(before)
        if plan.dry_run:
            self.layout_.addWidget(make_label(
                "ESSAI À BLANC : la requête d'écriture sera journalisée mais NON envoyée.", "ok", wrap=True))
        elif plan.backup_file is not None:
            self.layout_.addWidget(make_label(f"Sauvegarde de la valeur actuelle : {plan.backup_file}",
                                              "muted", wrap=True))
        self.phrase_edit = None if recipe.validated else self.add_phrase_field()
        self.add_buttons("Simuler (essai à blanc)" if plan.dry_run else ("Restaurer" if restore else "Écrire"),
                         "primary" if plan.dry_run else "danger")
        if self.phrase_edit is not None:
            self.phrase_edit.textChanged.connect(self._update)
        else:
            self.confirm_button.setEnabled(True)

    def _update(self, text: str = "") -> None:
        self.confirm_button.setEnabled(text.strip() == safety.WRITE_PHRASE)

    def phrase(self) -> str | None:
        return None if self.phrase_edit is None else self.phrase_edit.text().strip()


class ClearDtcDialog(_Dialog):
    """Effacement de DTC d'un autre calculateur : avertissement, accusé de lecture, « JE COMPRENDS »."""

    def __init__(self, recipe: Recipe, plan, parent=None) -> None:
        super().__init__("Effacer les défauts du calculateur", parent)
        self.recipe = recipe
        self.layout_.addWidget(make_label("Effacer les défauts", "title"))
        self.layout_.addWidget(make_label(recipe.nom, "cardtitle", wrap=True))
        warning = Card()
        warning.set_level("error")
        warning.body.addWidget(make_label(safety.SECURITY_SYSTEM_WARNING, "error", wrap=True))
        warning.body.addWidget(make_label(safety.DTC_CLEAR_EXPLANATION, None, wrap=True))
        self.layout_.addWidget(warning)
        lines = [d.describe() for d in plan.dtcs_before] or ["aucun défaut mémorisé"]
        self.layout_.addWidget(make_label("Défauts actuellement mémorisés :\n" + "\n".join(lines), None, wrap=True))
        if plan.dry_run:
            self.layout_.addWidget(make_label(
                "ESSAI À BLANC : la requête d'effacement sera journalisée mais NON envoyée.", "ok", wrap=True))
        self.ack_box = QCheckBox("J'ai lu cet avertissement.")
        self.layout_.addWidget(self.ack_box)
        self.phrase_edit = None if recipe.validated else self.add_phrase_field()
        self.add_buttons("Simuler (essai à blanc)" if plan.dry_run else "Effacer", "danger")
        self.ack_box.toggled.connect(self._update)
        if self.phrase_edit is not None:
            self.phrase_edit.textChanged.connect(self._update)

    def _update(self, *_args) -> None:
        phrase_ok = self.phrase_edit is None or self.phrase_edit.text().strip() == safety.WRITE_PHRASE
        self.confirm_button.setEnabled(self.ack_box.isChecked() and phrase_ok)

    def warning_acknowledged(self) -> bool:
        return self.ack_box.isChecked()

    def phrase(self) -> str | None:
        return None if self.phrase_edit is None else self.phrase_edit.text().strip()


class ValidateDialog(_Dialog):
    """Passage manuel à VALIDÉ : une note obligatoire et une date."""

    def __init__(self, recipe_title: str, parent=None) -> None:
        super().__init__("Marquer la recette comme validée", parent)
        self.layout_.addWidget(make_label("Marquer comme VALIDÉE", "title"))
        self.layout_.addWidget(make_label(recipe_title, "cardtitle", wrap=True))
        self.layout_.addWidget(make_label(
            "À ne faire qu'après avoir vérifié la recette (source, essai sur le véhicule). Ce passage est "
            "toujours manuel ; une écriture réussie ne valide jamais une recette.", "muted", wrap=True))
        self.layout_.addWidget(make_label("Note de validation (obligatoire) :"))
        self.note_edit = QPlainTextEdit()
        self.note_edit.setFixedHeight(90)
        self.layout_.addWidget(self.note_edit)
        self.layout_.addWidget(make_label("Date de validation (AAAA-MM-JJ) :"))
        self.date_edit = QLineEdit(date.today().isoformat())
        self.layout_.addWidget(self.date_edit)
        self.add_buttons("Marquer comme validée")
        self.note_edit.textChanged.connect(self._update)
        self.date_edit.textChanged.connect(self._update)

    def _update(self, *_args) -> None:
        try:
            date.fromisoformat(self.date_edit.text().strip())
            date_ok = True
        except ValueError:
            date_ok = False
        self.confirm_button.setEnabled(bool(self.note_edit.toPlainText().strip()) and date_ok)

    def values(self) -> tuple[str, str]:
        return self.note_edit.toPlainText().strip(), self.date_edit.text().strip()


# --------------------------------------------------------------------------
# Cartes
# --------------------------------------------------------------------------


@dataclass
class CardRefs:
    item: LoadedRecipe
    card: Card
    hint: QLabel
    buttons: dict[str, QPushButton] = field(default_factory=dict)
    status_badge: StatusBadge | None = None
    state_badge: StatusBadge | None = None


class _LogRelay(QObject):
    """Fait passer les lignes du journal (émises depuis le thread de travail) vers le thread UI."""

    line = Signal(str)


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------


class ConstructeurPage(Page):
    title = "Fonctions constructeur"
    subtitle = ("EXPÉRIMENTAL. Opérations sur d'autres calculateurs, décrites par des recettes JSON. "
                "Chaque fonction indique si elle a été vérifiée.")

    def __init__(self, state: AppState, recipes_dir: Path | None = None) -> None:
        super().__init__(state)
        self._recipes_dir = recipes_dir
        self._cards: dict[str, CardRefs] = {}

        self.tabs = QTabWidget()
        self.content.addWidget(self.tabs, 1)

        # -- onglet « Fonctions »
        functions = QWidget()
        functions.setObjectName("page")
        fl = QVBoxLayout(functions)
        fl.setContentsMargins(0, 12, 0, 0)
        fl.setSpacing(10)

        top = QHBoxLayout()
        self.dry_run = QCheckBox(DRY_RUN_TEXT)
        self.dry_run.setChecked(True)
        top.addWidget(self.dry_run, 1)
        self.reload_button = _button("Recharger les recettes")
        top.addWidget(self.reload_button)
        fl.addLayout(top)
        self.link_label = make_label("", "muted", wrap=True)
        fl.addWidget(self.link_label)
        self.empty = make_label("Aucune fonction chargée.", "cardtitle")
        fl.addWidget(self.empty)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        host.setObjectName("page")
        self.cards_layout = QVBoxLayout(host)
        self.cards_layout.setContentsMargins(0, 0, 8, 0)
        self.cards_layout.setSpacing(12)
        self.cards_layout.addStretch(1)
        scroll.setWidget(host)
        fl.addWidget(scroll, 1)

        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setFixedHeight(84)
        self.result.setPlaceholderText("Le résultat de la dernière opération apparaît ici.")
        fl.addWidget(self.result)
        self.unsupported = make_label(f"Non pris en charge : {safety.UNSUPPORTED_TEXT}.", "muted", wrap=True)
        fl.addWidget(self.unsupported)
        self.tabs.addTab(functions, "Fonctions")

        # -- onglet « Journal »
        journal = QWidget()
        journal.setObjectName("page")
        jl = QVBoxLayout(journal)
        jl.setContentsMargins(0, 12, 0, 0)
        row = QHBoxLayout()
        self.export_button = _button("Exporter en .txt...")
        self.clear_log_button = _button("Effacer l'affichage")
        row.addWidget(make_label("Trames envoyées et reçues, horodatées.", "muted"), 1)
        row.addWidget(self.export_button)
        row.addWidget(self.clear_log_button)
        jl.addLayout(row)
        self.journal = QPlainTextEdit()
        self.journal.setReadOnly(True)
        self.journal.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.journal.setStyleSheet("font-family: Consolas, 'Cascadia Mono', monospace; font-size: 13px;")
        jl.addWidget(self.journal, 1)
        self.tabs.addTab(journal, "Journal")

        # journal : abonnement au FrameLog partagé (les lignes arrivent du thread de travail)
        self._relay = _LogRelay(self)
        self._relay.line.connect(self.journal.appendPlainText)
        for entry in state.ecu_log.entries:
            self.journal.appendPlainText(entry.format())
        state.ecu_log.subscribe(lambda entry: self._relay.line.emit(entry.format()))

        self.reload_button.clicked.connect(self.reload)
        self.export_button.clicked.connect(self._on_export_clicked)
        self.clear_log_button.clicked.connect(self._on_clear_log)
        for signal in (state.vehicle_changed, state.connection_changed, state.busy_changed):
            signal.connect(self.refresh_buttons)
        self.reload()

    def on_show(self) -> None:
        self.reload()

    # -- chargement et cartes -------------------------------------------------------------------

    def reload(self) -> None:
        items = recipe_mod.load_recipes(self._recipes_dir)
        while self.cards_layout.count() > 1:  # on garde le stretch final
            taken = self.cards_layout.takeAt(0)
            if taken.widget():
                taken.widget().deleteLater()
        self._cards.clear()
        for item in items:
            refs = self._build_card(item)
            self._cards[item.path.stem] = refs
            self.cards_layout.insertWidget(self.cards_layout.count() - 1, refs.card)
        self.empty.setVisible(not items)
        self.refresh_buttons()

    def _build_card(self, item: LoadedRecipe) -> CardRefs:
        card = Card()
        head = QHBoxLayout()
        head.addWidget(make_label(item.title, "cardtitle", wrap=True), 1)
        refs = CardRefs(item, card, make_label("", "warn", wrap=True))
        if item.state in STATE_BADGE:
            text, level = STATE_BADGE[item.state]
            refs.state_badge = StatusBadge(text, level)
            head.addWidget(refs.state_badge)
        if item.statut == recipe_mod.STATUS_VALIDATED and item.usable:
            refs.status_badge = StatusBadge("VALIDÉ", "ok")
        else:
            refs.status_badge = StatusBadge("NON VÉRIFIÉ", "warn")
        head.addWidget(refs.status_badge)
        card.body.addLayout(head)

        meta = []
        if item.profil_vehicule:
            meta.append(f"Véhicule : {item.profil_vehicule}")
        if item.calculateur_nom:
            meta.append(f"Calculateur : {item.calculateur_nom}")
        if item.action:
            meta.append(f"Action : {ACTION_FR.get(item.action, item.action)}")
        if meta:
            card.body.addWidget(make_label("   |   ".join(meta), "muted", wrap=True))

        if item.state == recipe_mod.REJECTED:
            card.set_level("error")
            card.body.addWidget(make_label("Recette refusée : " + " ; ".join(item.problems), "error", wrap=True))
        elif item.state == recipe_mod.INCOMPLETE:
            card.body.addWidget(make_label(
                "Recette inutilisable tant que ces champs ne sont pas renseignés depuis une source vérifiée : "
                + ", ".join(p.replace("champ à renseigner : ", "") for p in item.problems),
                "muted", wrap=True))
        if item.usable and item.recipe.validated:
            note = f"Validée le {item.recipe.date_validation} : {item.recipe.notes_validation}"
            card.body.addWidget(make_label(note, "muted", wrap=True))
        card.body.addWidget(refs.hint)

        row = QHBoxLayout()
        action = item.action
        recipe = item.recipe
        if item.usable:
            self._add_button(refs, row, "read", "Lire", lambda r=recipe: self.on_read(r))
            if action == "ecrire_param":
                self._add_button(refs, row, "write", "Écrire", lambda r=recipe: self.on_write(r), "danger")
                self._add_button(refs, row, "restore", "Restaurer la sauvegarde",
                                 lambda r=recipe: self.on_restore(r))
            if action == "effacer_dtc":
                self._add_button(refs, row, "clear", "Effacer les défauts", lambda r=recipe: self.on_clear(r),
                                 "danger")
            row.addStretch(1)
            if recipe.validated:
                self._add_button(refs, row, "unvalidate", "Retirer la validation",
                                 lambda it=item: self.on_unvalidate(it))
            else:
                self._add_button(refs, row, "validate", "Marquer comme validée...",
                                 lambda it=item: self.on_validate(it))
            card.body.addLayout(row)
        return refs

    @staticmethod
    def _add_button(refs: CardRefs, row: QHBoxLayout, key: str, text: str, handler, role: str | None = None) -> None:
        button = _button(text, role)
        button.clicked.connect(lambda _checked=False: handler())
        refs.buttons[key] = button
        row.addWidget(button)

    def refresh_buttons(self, *_args) -> None:
        s = self.state
        if s.is_sim:
            self.link_label.setText("Liaison : simulation (faux calculateur construit d'après la recette).")
        else:
            self.link_label.setText(
                "Liaison : dongle ELM327. La connexion OBD standard est fermée automatiquement pour libérer le port.")
        for refs in self._cards.values():
            item = refs.item
            if not item.usable:
                refs.hint.setText("")
                continue
            match = s.profile is not None and s.profile.id == item.profil_vehicule
            refs.hint.setText("" if match else
                              f"Cette recette concerne le véhicule « {item.profil_vehicule} » : choisissez-le sur l'accueil.")
            for key, button in refs.buttons.items():
                if key in ("validate", "unvalidate"):
                    button.setEnabled(not s.busy)
                else:
                    button.setEnabled(match and not s.busy)

    # -- exécution -----------------------------------------------------------------------------------

    def _run(self, recipe: Recipe, dry_run: bool, fn, on_ok, on_err=None) -> None:
        s = self.state
        if not s.is_sim and s.connected:
            s.disconnect()  # libère le port série (python-obd) ; l'opération suivante passe après, dans la file
            s.message.emit("info", "Connexion OBD standard fermée pour les fonctions constructeur.")
        ctx = s.ecu_context(recipe)
        s.run(lambda: workers.run_ecu(ctx, recipe, dry_run, fn), on_ok, on_err or self._on_error)

    def _on_error(self, text: str) -> None:
        self.result.setPlainText("ÉCHEC : " + text)
        self.state.message.emit("error", text)

    def _show(self, text: str, level: str = "ok", short: str | None = None) -> None:
        """Détail dans la zone de résultat, résumé d'une ligne dans le bandeau de message."""
        self.result.setPlainText(text)
        self.state.message.emit(level, short or text.splitlines()[0])

    def _ask_checklist(self) -> Checklist | None:
        dialog = ChecklistDialog(self)
        if dialog.exec() != QDialog.Accepted:
            self.state.message.emit("info", "Opération annulée. Rien n'a été modifié.")
            return None
        return dialog.checklist()

    # -- lire ------------------------------------------------------------------------------------------

    def on_read(self, recipe: Recipe) -> None:
        self._run(recipe, self.dry_run.isChecked(), lambda s: s.read(),
                  lambda result: self._on_read_done(recipe, result))

    def _on_read_done(self, recipe: Recipe, result) -> None:
        if result.kind == "param":
            self._show(f"{recipe.nom}\nValeur lue ({recipe.did.hex().upper()}) : {result.text}",
                       short=f"{recipe.nom} : valeur lue {result.text}")
        else:
            lines = [d.describe() for d in result.dtcs] or ["aucun défaut"]
            self._show(f"{recipe.nom}\n{result.text} :\n" + "\n".join(lines),
                       short=f"{recipe.nom} : {result.text}")
        self.state.history_changed.emit()

    # -- écrire / restaurer -----------------------------------------------------------------------------

    def on_write(self, recipe: Recipe) -> None:
        self._start_param_flow(recipe, restore=False)

    def on_restore(self, recipe: Recipe) -> None:
        self._start_param_flow(recipe, restore=True)

    def _start_param_flow(self, recipe: Recipe, restore: bool) -> None:
        checklist = self._ask_checklist()  # étape 1
        if checklist is None:
            return
        dry = self.dry_run.isChecked()
        prepare = (lambda s: s.prepare_restore(checklist)) if restore else (lambda s: s.prepare_write(checklist))
        self._run(recipe, dry, prepare, lambda plan: self._confirm_param(recipe, plan, checklist))

    def _confirm_param(self, recipe: Recipe, plan, checklist: Checklist) -> None:
        dialog = WriteConfirmDialog(recipe, plan, self)  # étapes 4 et 5
        if dialog.exec() != QDialog.Accepted:
            self.state.message.emit("info", "Écriture annulée. Rien n'a été écrit.")
            self.result.setPlainText("Annulé avant écriture. Aucune modification du calculateur.")
            return
        phrase = dialog.phrase()
        self._run(recipe, plan.dry_run, lambda s: s.commit_write(plan, phrase, checklist),
                  lambda result: self._on_write_done(recipe, result))

    def _on_write_done(self, recipe: Recipe, result) -> None:
        plan = result.plan
        before, new = recipe.describe_value(plan.value_before), recipe.describe_value(plan.value_new)
        verb = "restauration" if plan.kind == "restore" else "écriture"
        if not result.sent:
            self._show(
                f"Essai à blanc terminé : rien n'a été envoyé au calculateur.\n"
                f"Valeur actuelle : {before}\nValeur prévue : {new}\n"
                "Pour une {} réelle, décochez « Essai à blanc ».".format(verb), "info")
        elif result.verified:
            self._show(f"{verb.capitalize()} vérifiée : {before} -> {recipe.describe_value(result.value_after)}\n"
                       f"Sauvegarde : {plan.backup_file}")
        else:
            self._show(
                f"ATTENTION : {verb} envoyée mais la relecture diffère.\nLu : "
                f"{recipe.describe_value(result.value_after)} ; attendu : {new}\n"
                "Utilisez « Restaurer la sauvegarde ».", "warn")
        self.state.history_changed.emit()

    # -- effacer les DTC --------------------------------------------------------------------------------------

    def on_clear(self, recipe: Recipe) -> None:
        checklist = self._ask_checklist()
        if checklist is None:
            return
        self._run(recipe, self.dry_run.isChecked(), lambda s: s.prepare_clear(checklist),
                  lambda plan: self._confirm_clear(recipe, plan, checklist))

    def _confirm_clear(self, recipe: Recipe, plan, checklist: Checklist) -> None:
        dialog = ClearDtcDialog(recipe, plan, self)
        if dialog.exec() != QDialog.Accepted:
            self.state.message.emit("info", "Effacement annulé. Rien n'a été modifié.")
            self.result.setPlainText("Annulé avant effacement. Aucune modification du calculateur.")
            return
        phrase, ack = dialog.phrase(), dialog.warning_acknowledged()
        self._run(recipe, plan.dry_run, lambda s: s.commit_clear(plan, phrase, ack, checklist),
                  lambda result: self._on_clear_done(recipe, result))

    def _on_clear_done(self, recipe: Recipe, result) -> None:
        if not result.sent:
            self._show("Essai à blanc terminé : l'effacement n'a PAS été envoyé.\n"
                       f"{len(result.plan.dtcs_before)} défaut(s) toujours en mémoire.", "info")
        else:
            left = result.dtcs_after or []
            text = f"Effacement envoyé. Défauts restants : {len(left)}\n" + "\n".join(d.describe() for d in left)
            self._show(text.strip(), "ok" if not left else "warn")
            if result.plan.backup_file:
                self.result.appendPlainText(f"Sauvegarde : {result.plan.backup_file}")
        self.state.history_changed.emit()

    # -- validation manuelle ------------------------------------------------------------------------------------

    def on_validate(self, item: LoadedRecipe) -> None:
        dialog = ValidateDialog(item.title, self)
        if dialog.exec() != QDialog.Accepted:
            return
        note, day = dialog.values()
        try:
            recipe_mod.mark_validated(item.path, note, day)
        except (ValueError, OSError) as exc:
            self.state.message.emit("error", f"Validation impossible : {exc}")
            return
        self.state.message.emit("ok", f"Recette « {item.title} » marquée comme VALIDÉE le {day}.")
        self.reload()

    def on_unvalidate(self, item: LoadedRecipe) -> None:
        try:
            recipe_mod.mark_unverified(item.path)
        except (ValueError, OSError) as exc:
            self.state.message.emit("error", f"Opération impossible : {exc}")
            return
        self.state.message.emit("info", f"Recette « {item.title} » remise en NON VÉRIFIÉE.")
        self.reload()

    # -- journal ------------------------------------------------------------------------------------------------------

    def export_journal(self, path: Path | str) -> Path:
        s = self.state
        header = [
            f"Liaison : {'simulation' if s.is_sim else 'ELM327'}",
            f"Véhicule choisi : {s.vehicle_text()}",
            f"Recettes chargées : {', '.join(p for p in self._cards) or 'aucune'}",
        ]
        return s.ecu_log.export(path, header)

    def _on_export_clicked(self) -> None:
        default = f"journal_constructeur_{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt"
        path, _ = QFileDialog.getSaveFileName(self, "Exporter le journal", default, "Texte (*.txt)")
        if not path:
            return
        try:
            saved = self.export_journal(path)
        except OSError as exc:
            self.state.message.emit("error", f"Export impossible : {exc}")
            return
        self.state.message.emit("ok", f"Journal exporté : {saved}")

    def _on_clear_log(self) -> None:
        self.journal.clear()  # n'efface que l'affichage ; le journal en mémoire reste exportable
