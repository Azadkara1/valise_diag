"""Flux d'une recette : lecture, écriture, sauvegarde, restauration, effacement de DTC.

Écriture d'un paramètre, dans cet ordre (les étapes 1, 4 et 5 sont des dialogues de l'interface ;
les garde-fous sont RE-VÉRIFIÉS ici, pour ne pas dépendre de l'interface) :
  1. checklist (chargeur branché, contact mis moteur éteint)         -> `prepare_*` la refuse sinon
  2. lecture de la valeur actuelle                                   -> prepare_write
  3. sauvegarde en base + fichier var/backups/<date>_<recette>.json   -> prepare_write
  4. affichage avant / après                                         -> interface
  5. recette NON_VERIFIE : saisie de « JE COMPRENDS »                -> commit_write l'exige
  6. écriture d'UN seul paramètre                                    -> commit_write
  7. relecture et comparaison                                        -> commit_write
  8. restauration de la sauvegarde                                   -> prepare_restore + commit_write

Seul un `commit_*` AVEC SUCCÈS valide un essai à blanc (action « write » / « clear » en mode dryrun) :
une simple préparation est enregistrée sous l'action « prepare » et ne compte pas.

Dry-run (par défaut) : les lectures partent, les écritures (0x2E) et effacements (0x14) sont seulement
journalisés. Une écriture RÉELLE exige qu'un essai à blanc de cette recette ait déjà réussi.
Toute réponse négative stoppe le flux (exception NegativeResponse).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..db import Database
from . import safety
from .protocol import DtcRecord, NegativeResponse, UdsClient, UdsError
from .recipe import Recipe
from .safety import SafetyViolation
from .transport import FrameLog, IsoTpLink, LinkConfig, TransportError

SESSION_SUBFUNCTION = {"etendue": 0x03}  # « par_defaut » : aucune requête de session n'est envoyée


class EcuError(Exception):
    """Le flux est refusé ou interrompu (message lisible, en français)."""


@dataclass
class Checklist:
    battery_charger: bool = False
    ignition_on_engine_off: bool = False

    def complete(self) -> bool:
        return self.battery_charger and self.ignition_on_engine_off


@dataclass
class ReadResult:
    recipe_id: str
    kind: str  # param | dtc
    value: bytes | None = None
    text: str = ""
    dtcs: list[DtcRecord] = field(default_factory=list)


@dataclass
class WritePlan:
    recipe: Recipe
    kind: str  # write | restore
    did: bytes
    value_before: bytes
    value_new: bytes
    dry_run: bool
    backup_file: Path | None = None
    backup_id: int | None = None
    source_backup_id: int | None = None  # restauration : sauvegarde d'origine


@dataclass
class WriteResult:
    plan: WritePlan
    sent: bool  # False = rien n'a été envoyé (dry-run)
    value_after: bytes | None = None
    verified: bool | None = None  # None = relecture non applicable (dry-run)

    @property
    def dry_run(self) -> bool:
        return not self.sent


@dataclass
class ClearPlan:
    recipe: Recipe
    dtcs_before: list[DtcRecord]
    dry_run: bool
    backup_file: Path | None = None
    backup_id: int | None = None


@dataclass
class ClearResult:
    plan: ClearPlan
    sent: bool
    dtcs_after: list[DtcRecord] | None = None


class EcuSession:
    """Une liaison ouverte vers UN calculateur, pour UNE recette. À utiliser avec `with`."""

    def __init__(self, recipe: Recipe, link: IsoTpLink, log: FrameLog, db: Database,
                 backups_dir: Path, dry_run: bool = True, source_label: str = "") -> None:
        self.recipe = recipe
        self.link = link
        self.log = log
        self.db = db
        self.backups_dir = Path(backups_dir)
        self.dry_run = dry_run
        self.source_label = source_label
        self.client = UdsClient(link, log, dry_run=dry_run)
        self._opened = False
        self._diag_session_open = False

    # -- ouverture / fermeture de la liaison ----------------------------------------------

    def __enter__(self) -> "EcuSession":
        r = self.recipe
        self.log.info(
            f"Recette « {r.id} » ({r.statut}) - mode {'ESSAI À BLANC (aucune écriture envoyée)' if self.dry_run else 'RÉEL'}"
        )
        self.link.open(LinkConfig(r.protocole, r.request_id, r.response_id))
        self._opened = True
        return self

    def __exit__(self, *exc_info) -> None:
        try:
            self._end_diag_session()
        finally:
            if self._opened:
                self.link.close()
                self._opened = False

    def _start_diag_session(self) -> None:
        sub = SESSION_SUBFUNCTION.get(self.recipe.session_diagnostic)
        if sub is None:
            return
        self.client.session_control(sub)
        self._diag_session_open = True

    def _end_diag_session(self) -> None:
        if self._diag_session_open:
            self._diag_session_open = False
            try:
                self.client.session_control(0x01)  # retour à la session par défaut
            except (UdsError, TransportError, SafetyViolation) as exc:
                self.log.info(f"Retour à la session par défaut non confirmé : {exc}")

    # -- suivi (journal + base) ------------------------------------------------------------------

    @property
    def mode(self) -> str:
        return "dryrun" if self.dry_run else "real"

    def _record(self, action: str, ok: bool, summary: str) -> None:
        self.db.record_ecu_run(self.recipe.id, self.mode, action, ok, summary)
        self.log.info(f"Résultat ({action}) : {'OK' if ok else 'ÉCHEC'} - {summary}")

    def _guard(self, action: str, fn):
        """Exécute `fn`, enregistre le résultat, laisse remonter les erreurs lisibles."""
        try:
            result = fn()
        except (NegativeResponse, UdsError, TransportError, SafetyViolation, EcuError) as exc:
            self.log.add("ERR", str(exc))
            self._record(action, False, str(exc))
            raise
        return result

    # -- garde-fous communs ----------------------------------------------------------------

    def _require_action(self, *allowed: str) -> None:
        if self.recipe.action not in allowed:
            raise EcuError(
                f"Cette recette est de type « {self.recipe.action} » : opération impossible "
                f"(attendu : {' ou '.join(allowed)})."
            )

    def _require_checklist(self, checklist: Checklist | None) -> None:
        if checklist is None or not checklist.complete():
            raise EcuError(
                "Checklist incomplète : " + " ".join(text for _key, text in safety.CHECKLIST_ITEMS)
                + " Cochez tout avant de continuer."
            )

    def _require_prior_dry_run(self, action: str) -> None:
        if not self.dry_run and not self.db.has_successful_dry_run(self.recipe.id, action):
            raise EcuError(
                "Premier essai de cette recette : lancez d'abord un essai à blanc (dry-run) qui aboutit, "
                "avant toute écriture réelle."
            )

    # -- lecture ----------------------------------------------------------------------------------

    def read(self) -> ReadResult:
        if self.recipe.action in ("lire_dtc", "effacer_dtc"):
            return self._guard("read", self._read_dtcs)
        return self._guard("read", self._read_param)

    def _read_dtcs(self) -> ReadResult:
        self._start_diag_session()
        dtcs = self.client.read_dtcs(self.recipe.status_mask)
        text = f"{len(dtcs)} défaut(s) lu(s)" if dtcs else "aucun défaut"
        self._record("read", True, text)
        return ReadResult(self.recipe.id, "dtc", text=text, dtcs=dtcs)

    def _read_param(self) -> ReadResult:
        self._start_diag_session()
        value = self.client.read_did(self.recipe.did)
        text = self.recipe.describe_value(value)
        self._record("read", True, f"{self.recipe.did.hex().upper()} = {text}")
        return ReadResult(self.recipe.id, "param", value=value, text=text)

    # -- sauvegardes -------------------------------------------------------------------------------

    def _backup_path(self) -> Path:
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = self.backups_dir / f"{stamp}_{self.recipe.id}.json"
        n = 2
        while path.exists():
            path = self.backups_dir / f"{stamp}-{n}_{self.recipe.id}.json"
            n += 1
        return path

    def _backup_header(self) -> dict:
        r = self.recipe
        return {
            "recette": r.id, "nom": r.nom, "profil_vehicule": r.profil_vehicule,
            "calculateur": r.calculateur_nom,
            "adresse_requete": f"{r.request_id:03X}", "adresse_reponse": f"{r.response_id:03X}",
            "protocole": r.protocole, "source_liaison": self.source_label,
            "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        }

    def _backup_param(self, value: bytes) -> tuple[Path, int]:
        path = self._backup_path()
        data = {**self._backup_header(), "type": "param", "did": self.recipe.did.hex().upper(),
                "valeur": value.hex().upper()}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        backup_id = self.db.save_ecu_backup(self.recipe.id, "param", str(path),
                                            did=data["did"], value_hex=data["valeur"])
        self.log.info(f"Sauvegarde : {path}")
        return path, backup_id

    def _backup_dtcs(self, dtcs: list[DtcRecord]) -> tuple[Path, int]:
        path = self._backup_path()
        records = [{"dtc": d.dtc_hex, "status": d.status} for d in dtcs]
        data = {**self._backup_header(), "type": "dtc", "defauts": records}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        backup_id = self.db.save_ecu_backup(self.recipe.id, "dtc", str(path), dtc_json=json.dumps(records))
        self.log.info(f"Sauvegarde : {path}")
        return path, backup_id

    # -- écriture d'un paramètre : étapes 1 à 3 ----------------------------------------------------

    def prepare_write(self, checklist: Checklist | None) -> WritePlan:
        self._require_action("ecrire_param")
        return self._guard("prepare", lambda: self._prepare_param(
            checklist, "write", self.recipe.new_value, None))

    def prepare_restore(self, checklist: Checklist | None) -> WritePlan:
        """Prépare la restauration de la dernière sauvegarde (valeur d'avant la dernière écriture)."""
        self._require_action("ecrire_param")
        backup = self.db.latest_ecu_backup(self.recipe.id, "param")
        if backup is None:
            raise EcuError("Aucune sauvegarde à restaurer pour cette recette.")
        value = bytes.fromhex(backup["value_hex"])
        return self._guard("prepare", lambda: self._prepare_param(
            checklist, "restore", value, backup["id"]))

    def _prepare_param(self, checklist, kind: str, value_new: bytes, source_backup_id) -> WritePlan:
        self._require_checklist(checklist)  # étape 1
        self._require_prior_dry_run("write")
        self._start_diag_session()
        self.log.info("Étape 2 : lecture de la valeur actuelle")
        before = self.client.read_did(self.recipe.did)
        plan = WritePlan(self.recipe, kind, self.recipe.did, before, value_new, self.dry_run,
                         source_backup_id=source_backup_id)
        if self.dry_run:
            self.log.info("Étape 3 : sauvegarde non nécessaire en essai à blanc (rien ne sera écrit)")
        else:
            self.log.info("Étape 3 : sauvegarde de la valeur actuelle")
            plan.backup_file, plan.backup_id = self._backup_param(before)
        self._record("prepare", True, f"{kind} préparé : {self.recipe.describe_value(before)} -> "
                                 f"{self.recipe.describe_value(value_new)}")
        return plan

    # -- écriture d'un paramètre : étapes 5 à 7 ------------------------------------------------------

    def commit_write(self, plan: WritePlan, acknowledgement: str | None = None,
                     checklist: Checklist | None = None) -> WriteResult:
        action = "restore" if plan.kind == "restore" else "write"
        return self._guard(action, lambda: self._commit_param(plan, acknowledgement, checklist, action))

    def _commit_param(self, plan: WritePlan, acknowledgement, checklist, action: str) -> WriteResult:
        self._require_action("ecrire_param")
        if plan.recipe is not self.recipe and plan.recipe.id != self.recipe.id:
            raise EcuError("Ce plan d'écriture concerne une autre recette.")
        if plan.dry_run != self.dry_run:
            raise EcuError("Le mode (essai à blanc / réel) a changé depuis la préparation : recommencez.")
        self._require_checklist(checklist)
        if not self.recipe.validated:  # étape 5
            safety.require_phrase(acknowledgement)
        self._require_prior_dry_run("write")
        if not self.dry_run and plan.backup_id is None:
            raise EcuError("Aucune sauvegarde de la valeur actuelle : écriture refusée.")

        self._start_diag_session()
        self.client.tester_present()
        current = self.client.read_did(plan.did)
        if current != plan.value_before:
            raise EcuError(
                "La valeur a changé depuis la sauvegarde "
                f"({self.recipe.describe_value(plan.value_before)} -> {self.recipe.describe_value(current)}) : "
                "recommencez depuis le début."
            )
        self.log.info("Étape 6 : écriture d'UN seul paramètre")
        sent = self.client.write_did(plan.did, plan.value_new)
        if not sent:
            self.db.record_ecu_run(self.recipe.id, self.mode, action, True,
                                   "essai à blanc : écriture NON envoyée")
            self.log.info("Essai à blanc terminé : rien n'a été écrit")
            return WriteResult(plan, sent=False)

        self.log.info("Étape 7 : relecture et comparaison")
        after = self.client.read_did(plan.did)
        verified = after == plan.value_new
        summary = (f"écrit et vérifié : {self.recipe.describe_value(after)}" if verified else
                   f"ÉCRIT mais la relecture diffère : lu {self.recipe.describe_value(after)}, "
                   f"attendu {self.recipe.describe_value(plan.value_new)}")
        self.db.record_ecu_run(self.recipe.id, self.mode, action, verified, summary)
        self.log.info(summary)
        if verified and plan.kind == "restore" and plan.source_backup_id is not None:
            self.db.mark_ecu_backup_restored(plan.source_backup_id)
        return WriteResult(plan, sent=True, value_after=after, verified=verified)

    # -- effacement de DTC d'un autre calculateur ------------------------------------------------------

    def prepare_clear(self, checklist: Checklist | None) -> ClearPlan:
        self._require_action("effacer_dtc")
        return self._guard("prepare", lambda: self._prepare_clear(checklist))

    def _prepare_clear(self, checklist) -> ClearPlan:
        self._require_checklist(checklist)
        self._require_prior_dry_run("clear")
        self._start_diag_session()
        self.log.info("Lecture des défauts avant effacement")
        dtcs = self.client.read_dtcs(self.recipe.status_mask)
        plan = ClearPlan(self.recipe, dtcs, self.dry_run)
        if self.dry_run:
            self.log.info("Sauvegarde non nécessaire en essai à blanc (rien ne sera effacé)")
        else:
            plan.backup_file, plan.backup_id = self._backup_dtcs(dtcs)
        self._record("prepare", True, f"effacement préparé : {len(dtcs)} défaut(s) à effacer")
        return plan

    def commit_clear(self, plan: ClearPlan, acknowledgement: str | None = None,
                     warning_acknowledged: bool = False, checklist: Checklist | None = None) -> ClearResult:
        return self._guard("clear", lambda: self._commit_clear(plan, acknowledgement,
                                                               warning_acknowledged, checklist))

    def _commit_clear(self, plan: ClearPlan, acknowledgement, warning_acknowledged, checklist) -> ClearResult:
        self._require_action("effacer_dtc")
        if plan.dry_run != self.dry_run:
            raise EcuError("Le mode (essai à blanc / réel) a changé depuis la préparation : recommencez.")
        self._require_checklist(checklist)
        if not warning_acknowledged:
            raise EcuError(f"{safety.SECURITY_SYSTEM_WARNING} Confirmez avoir lu cet avertissement.")
        if not self.recipe.validated:
            safety.require_phrase(acknowledgement)
        self._require_prior_dry_run("clear")
        if not self.dry_run and plan.backup_id is None:
            raise EcuError("Aucune sauvegarde des défauts : effacement refusé.")

        self._start_diag_session()
        self.client.tester_present()
        sent = self.client.clear_dtcs(self.recipe.dtc_group)
        if not sent:
            self.db.record_ecu_run(self.recipe.id, self.mode, "clear", True,
                                   "essai à blanc : effacement NON envoyé")
            self.log.info("Essai à blanc terminé : rien n'a été effacé")
            return ClearResult(plan, sent=False)
        after = self.client.read_dtcs(self.recipe.status_mask)
        summary = f"effacement envoyé ; défauts restants : {len(after)}"
        self.db.record_ecu_run(self.recipe.id, self.mode, "clear", True, summary)
        self.log.info(summary)
        return ClearResult(plan, sent=True, dtcs_after=after)
