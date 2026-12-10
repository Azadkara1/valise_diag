"""Accès au véhicule : interface Backend, ObdBackend (réel) et SimBackend.

Seules opérations autorisées : lecture (VIN, DTC, freeze frame, PID live) et
effacement des DTC (mode 04). Aucune autre écriture n'est implémentée.
"""

from __future__ import annotations

import copy
import json
import logging
import random
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from . import ports


class BackendError(Exception):
    """Erreur d'accès au véhicule / à l'adaptateur (message lisible, sans traceback)."""


class NoAdapterError(BackendError):
    """Aucun adaptateur OBD détecté."""


@dataclass(frozen=True)
class FreezeFrame:
    """Freeze frame (mode 02) : le DTC déclencheur et les valeurs figées."""

    dtc: str | None
    values: dict[str, str]  # nom de PID python-obd -> valeur formatée
    frame: int = 0


@dataclass(frozen=True)
class DtcReadout:
    stored: list[str]  # mode 03
    pending: list[str] | None  # mode 07 (None = non disponible)
    permanent: list[str] | None  # mode 0A (None = non disponible)


# PID mode 01 (nom python-obd) -> libellé FR, relevés dans une freeze frame (mode 02).
FREEZE_PIDS: dict[str, str] = {
    "FUEL_STATUS": "État du circuit carburant",
    "ENGINE_LOAD": "Charge moteur",
    "COOLANT_TEMP": "Température liquide de refroidissement",
    "SHORT_FUEL_TRIM_1": "Correction carburant court terme (banque 1)",
    "LONG_FUEL_TRIM_1": "Correction carburant long terme (banque 1)",
    "INTAKE_PRESSURE": "Pression d'admission",
    "RPM": "Régime moteur",
    "SPEED": "Vitesse du véhicule",
    "INTAKE_TEMP": "Température d'air d'admission",
    "THROTTLE_POS": "Position papillon",
}

# PID affichés par la commande « live ».
LIVE_PIDS: dict[str, str] = {
    "RPM": "Régime moteur",
    "SPEED": "Vitesse du véhicule",
    "COOLANT_TEMP": "Température liquide de refroidissement",
    "ENGINE_LOAD": "Charge moteur",
    "THROTTLE_POS": "Position papillon",
    "INTAKE_TEMP": "Température d'air d'admission",
}

PID_LABELS_FR: dict[str, str] = {**FREEZE_PIDS, **LIVE_PIDS}


class Backend(ABC):
    """Interface commune au backend réel et au simulateur."""

    name: str = "?"
    notice: str | None = None  # information à afficher à l'utilisateur après connect()

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def get_vin(self) -> str | None: ...

    @abstractmethod
    def read_dtcs(self) -> DtcReadout: ...

    @abstractmethod
    def read_freeze_frame(self, frame: int = 0) -> FreezeFrame | None: ...

    @abstractmethod
    def clear_dtcs(self) -> bool:
        """Mode 04. True si la commande a été acceptée par le calculateur."""

    @abstractmethod
    def read_live(self, names: list[str]) -> dict[str, str]: ...

    def supported_pids(self, names: list[str]) -> list[str]:
        """Sous-ensemble de `names` que le véhicule sait fournir (par défaut : tous)."""
        return list(names)

    def __enter__(self) -> "Backend":
        self.connect()
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()


# --------------------------------------------------------------------------
# Backend réel (python-obd)
# --------------------------------------------------------------------------


# Textes de FUEL_STATUS (python-obd, anglais) -> français.
FUEL_STATUS_FR = {
    "Open loop due to insufficient engine temperature":
        "Boucle ouverte (moteur trop froid)",
    "Closed loop, using oxygen sensor feedback to determine fuel mix":
        "Boucle fermée (régulation par sonde O2)",
    "Open loop due to engine load OR fuel cut due to deceleration":
        "Boucle ouverte (forte charge ou coupure en décélération)",
    "Open loop due to system failure":
        "Boucle ouverte (défaut du système)",
    "Closed loop, using at least one oxygen sensor but there is a fault in the feedback system":
        "Boucle fermée (défaut dans la régulation par sonde O2)",
}


def format_value(value) -> str:
    """Formate une valeur renvoyée par python-obd (Quantity pint, tuple, str...)."""
    if hasattr(value, "magnitude") and hasattr(value, "units"):
        magnitude = value.magnitude
        if isinstance(magnitude, float):
            magnitude = f"{round(magnitude, 1):g}"
        return f"{magnitude} {value.units:~P}".strip()
    if isinstance(value, (tuple, list)):
        parts = [FUEL_STATUS_FR.get(str(v), str(v)) for v in value if v]
        return " / ".join(parts) if parts else "-"
    return str(value)


class ObdBackend(Backend):
    """Dongle ELM327 réel, via python-obd."""

    def __init__(self, port: str | None = None, debug: bool = False) -> None:
        self._port = port
        self._debug = debug
        self._conn = None

    @property
    def name(self) -> str:  # type: ignore[override]
        return f"obd:{self._port or 'auto'}"

    # -- connexion ---------------------------------------------------------

    def connect(self) -> None:
        import obd
        from obd import OBDStatus

        port = self._port
        if port is None:
            adapters = ports.find_adapters()
            if not adapters:
                raise NoAdapterError(_no_adapter_message())
            port = adapters[0].device
            self._port = port

        # python-obd journalise ses échecs en WARNING/ERROR : on les remplace
        # par des messages clairs (logs complets avec --debug).
        if self._debug:
            logging.basicConfig(level=logging.DEBUG)
        else:
            logging.getLogger("obd").setLevel(logging.CRITICAL)

        try:
            conn = obd.OBD(portstr=port, fast=False)
        except Exception as exc:  # erreurs bas niveau pyserial / OS
            raise BackendError(f"impossible d'ouvrir le port {port} : {exc}") from exc

        status = conn.status()
        if status == OBDStatus.NOT_CONNECTED:
            conn.close()
            raise BackendError(
                f"impossible de dialoguer avec l'adaptateur sur {port} "
                "(port occupé par un autre programme, ou ce n'est pas un ELM327)."
            )
        if status == OBDStatus.ELM_CONNECTED:
            conn.close()
            raise BackendError(
                f"adaptateur trouvé sur {port}, mais pas de tension côté véhicule : "
                "vérifiez que l'adaptateur est branché sur la prise OBD et le contact mis."
            )
        if status == OBDStatus.OBD_CONNECTED:
            conn.close()
            raise BackendError(
                f"adaptateur trouvé sur {port}, contact détecté, mais aucun calculateur "
                "ne répond (protocole non reconnu ?)."
            )
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # -- helpers -----------------------------------------------------------

    def _query(self, cmd, force: bool = False):
        if self._conn is None:
            raise BackendError("pas de connexion au véhicule.")
        try:
            return self._conn.query(cmd, force=force)
        except Exception as exc:
            raise BackendError(f"erreur de communication avec l'adaptateur : {exc}") from exc

    def _read_codes(self, cmd, force: bool = False) -> list[str] | None:
        """Liste de codes, ou None si le calculateur ne répond pas à cette requête."""
        response = self._query(cmd, force=force)
        if not response.messages or response.value is None:
            return None
        return [code for code, _desc in response.value]

    # -- lecture -----------------------------------------------------------

    def get_vin(self) -> str | None:
        import obd

        response = self._query(obd.commands.VIN)
        if response.is_null():
            return None
        vin = response.value
        if isinstance(vin, (bytes, bytearray)):
            vin = vin.decode("ascii", errors="ignore")
        return str(vin).strip() or None

    def read_dtcs(self) -> DtcReadout:
        import obd

        stored = self._read_codes(obd.commands.GET_DTC)
        if stored is None:
            raise BackendError(
                "le calculateur ne répond pas à la lecture des codes défaut (mode 03)."
            )
        pending = self._read_codes(obd.commands.GET_CURRENT_DTC)
        # python-obd 0.7.3 ne connaît pas le mode 0A : requête brute.
        permanent = self._read_codes(permanent_dtc_command(), force=True)
        return DtcReadout(stored=stored, pending=pending, permanent=permanent)

    def read_freeze_frame(self, frame: int = 0) -> FreezeFrame | None:
        """Mode 02, requête brute (python-obd ne sait pas le faire proprement).

        python-obd génère les commandes mode 02 en recopiant celles du mode 01
        (« 0202 »), sans l'octet de numéro de trame que la norme impose
        (« 02 02 00 »), et son décodeur lit un octet de trop. On construit
        donc les requêtes nous-mêmes. NON VALIDÉ sur matériel réel.
        """
        import obd

        dtc_resp = self._query(freeze_command("FREEZE_DTC", frame), force=True)
        if not dtc_resp.messages or dtc_resp.value is None:
            return None  # pas de freeze frame stockée (DTC = 0000) ou pas de réponse
        dtc_code = dtc_resp.value[0]

        values: dict[str, str] = {}
        for pid_name in FREEZE_PIDS:
            mode1_cmd = obd.commands[pid_name]
            if not self._conn.supports(mode1_cmd):
                continue  # le mode 02 n'expose qu'un sous-ensemble du mode 01
            response = self._query(freeze_command(pid_name, frame), force=True)
            if response.messages and response.value is not None:
                values[pid_name] = format_value(response.value)
        return FreezeFrame(dtc=dtc_code, values=values, frame=frame)

    def supported_pids(self, names: list[str]) -> list[str]:
        import obd

        if self._conn is None:
            raise BackendError("pas de connexion au véhicule.")
        return [n for n in names if self._conn.supports(obd.commands[n])]

    def read_live(self, names: list[str]) -> dict[str, str]:
        import obd

        result: dict[str, str] = {}
        for pid_name in names:
            cmd = obd.commands[pid_name]
            if not self._conn.supports(cmd):
                result[pid_name] = "non supporté"
                continue
            response = self._query(cmd)
            result[pid_name] = "-" if response.is_null() else format_value(response.value)
        return result

    # -- effacement --------------------------------------------------------

    def clear_dtcs(self) -> bool:
        import obd

        # Attention : le décodeur de CLEAR_DTC renvoie None, donc is_null() est
        # toujours vrai. On se fie à la présence d'une réponse (positive : « 44 »).
        response = self._query(obd.commands.CLEAR_DTC)
        return bool(response.messages)


def freeze_command(pid_name: str, frame: int = 0):
    """Commande brute mode 02 « 02 <PID> <trame> » pour un PID du mode 01."""
    from obd import OBDCommand, commands
    from obd.protocols import ECU

    base = commands[pid_name]
    pid_hex = base.command[2:]  # ex. b"0C"
    command = b"02" + pid_hex + f"{frame:02X}".encode()

    def decode(messages):
        # Réponse : 42 <PID> <trame> <données...>. On retire l'octet de trame
        # pour réutiliser le décodeur du mode 01 (qui attend 41 <PID> <données...>).
        shim = copy.copy(messages[0])
        shim.data = shim.data[:2] + shim.data[3:]
        return base.decode([shim])

    if pid_name == "FREEZE_DTC":
        from obd.decoders import parse_dtc

        def decode(messages):  # noqa: F811
            # Le single_dtc de python-obd passe un bytearray à parse_dtc, qui ne
            # reconnaît « pas de DTC » (0000) que pour un tuple : on convertit.
            return parse_dtc(tuple(messages[0].data[3:5]))

    return OBDCommand(
        f"FF{frame}_{pid_name}",
        f"Freeze frame {frame} : {base.desc}",
        command,
        base.bytes + 1,
        decode,
        ECU.ENGINE,
        False,
    )


def permanent_dtc_command():
    """Mode 0A (codes permanents), absent de python-obd 0.7.3."""
    from obd import OBDCommand
    from obd.decoders import dtc
    from obd.protocols import ECU

    return OBDCommand("GET_PERMANENT_DTC", "Get permanent DTCs", b"0A", 0, dtc, ECU.ALL, False)


def _no_adapter_message() -> str:
    msg = "aucun adaptateur détecté (aucun port série CH340, VID 1A86, trouvé)."
    others = ports.list_serial_ports()
    if others:
        listing = ", ".join(f"{p.device} ({p.description or 'sans description'})" for p in others)
        msg += (
            f" Autres ports présents : {listing}. "
            "Si l'un d'eux est votre adaptateur, désignez-le avec --port."
        )
    msg += " Pour tester sans dongle : option --sim."
    return msg


# --------------------------------------------------------------------------
# Simulateur
# --------------------------------------------------------------------------

SIM_VIN = "SMU00000000000001"  # 17 caractères, sans I, O, Q (format VIN valide)

# Freeze frames simulées, par DTC déclencheur (valeurs au format de format_value()).
_SIM_FREEZE: dict[str, dict[str, str]] = {
    "P0420": {
        "FUEL_STATUS": FUEL_STATUS_FR["Closed loop, using oxygen sensor feedback to determine fuel mix"],
        "ENGINE_LOAD": "41.2 %",
        "COOLANT_TEMP": "88 °C",
        "SHORT_FUEL_TRIM_1": "-0.8 %",
        "LONG_FUEL_TRIM_1": "1.6 %",
        "INTAKE_PRESSURE": "58 kPa",
        "RPM": "2105 rpm",
        "SPEED": "92 kph",
        "INTAKE_TEMP": "31 °C",
        "THROTTLE_POS": "24.7 %",
    },
    "P0300": {
        "FUEL_STATUS": FUEL_STATUS_FR["Closed loop, using oxygen sensor feedback to determine fuel mix"],
        "ENGINE_LOAD": "78.4 %",
        "COOLANT_TEMP": "91 °C",
        "SHORT_FUEL_TRIM_1": "9.4 %",
        "LONG_FUEL_TRIM_1": "12.5 %",
        "INTAKE_PRESSURE": "96 kPa",
        "RPM": "3650 rpm",
        "SPEED": "74 kph",
        "INTAKE_TEMP": "35 °C",
        "THROTTLE_POS": "52.9 %",
    },
}

SCENARIO_NONE = "aucun"
_NONE_ALIASES = {"", "aucun", "aucun défaut", "aucun defaut", "none", "0"}
SCENARIO_HELP = "« aucun défaut », « P0420 », « P0171 + P0300 » (ou toute liste de codes)"


def parse_scenario(text: str) -> tuple[str, list[str]]:
    """'P0171 + P0300' -> ('P0171+P0300', ['P0171', 'P0300']) ; 'aucun défaut' -> ('aucun', [])."""
    if text.strip().lower() in _NONE_ALIASES:
        return SCENARIO_NONE, []
    codes = re.findall(r"[PCBU][0-9A-F]{4}", text.upper())
    if not codes:
        raise BackendError(f"scénario de simulation inconnu : « {text} ». Exemples : {SCENARIO_HELP}.")
    codes = list(dict.fromkeys(codes))
    return "+".join(codes), codes


class SimBackend(Backend):
    """Simulateur : même interface que ObdBackend, sans matériel.

    L'état (codes présents/effacés) est conservé dans `state_path` entre deux
    lancements du programme : sans cela, un `clear` suivi d'un `scan` (deux
    processus distincts) ne pourrait jamais montrer la liste vide.
    """

    def __init__(
        self,
        scenario: str,
        state_path: Path | None = None,
        profile_id: str = "default",
        permanent: list[str] | None = None,
        reset: bool = False,
    ) -> None:
        self.scenario_key, self._initial_codes = parse_scenario(scenario)
        self._state_path = state_path
        self._profile_id = profile_id
        self._permanent_initial = list(permanent or [])
        self._reset = reset
        self._state: dict = {}
        self._rng = random.Random(42)
        self.name = f"sim:{self.scenario_key}"

    # -- état --------------------------------------------------------------

    def _initial_state(self) -> dict:
        freeze = None
        for code in self._initial_codes:
            if code in _SIM_FREEZE:
                freeze = {"dtc": code, "values": dict(_SIM_FREEZE[code])}
                break
        return {
            "scenario": self.scenario_key,
            "stored": list(self._initial_codes),
            "pending": [],
            "permanent": list(self._permanent_initial),
            "freeze": freeze,
        }

    def _load_all(self) -> dict:
        if self._state_path and self._state_path.exists():
            try:
                return json.loads(self._state_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return {}
        return {}

    def _save(self) -> None:
        if not self._state_path:
            return
        data = self._load_all()
        data[self._profile_id] = self._state
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def connect(self) -> None:
        initial = self._initial_state()
        saved = self._load_all().get(self._profile_id)
        if saved and saved.get("scenario") == self.scenario_key and not self._reset:
            self._state = saved
            if saved != initial:
                self.notice = (
                    "simulation : l'état du scénario a été modifié par un effacement précédent "
                    "(option --sim-reset pour le restaurer)."
                )
        else:
            self._state = initial
            self._save()

    def close(self) -> None:
        self._save()

    # -- lecture -----------------------------------------------------------

    def get_vin(self) -> str | None:
        return SIM_VIN

    def read_dtcs(self) -> DtcReadout:
        return DtcReadout(
            stored=list(self._state["stored"]),
            pending=list(self._state["pending"]),
            permanent=list(self._state["permanent"]),
        )

    def read_freeze_frame(self, frame: int = 0) -> FreezeFrame | None:
        freeze = self._state.get("freeze")
        if frame != 0 or not freeze:
            return None
        return FreezeFrame(dtc=freeze["dtc"], values=dict(freeze["values"]), frame=0)

    def read_live(self, names: list[str]) -> dict[str, str]:
        rpm = self._rng.randint(780, 880)
        base = {
            "RPM": f"{rpm} rpm",
            "SPEED": "0 kph",
            "COOLANT_TEMP": f"{self._rng.randint(86, 90)} °C",
            "ENGINE_LOAD": f"{self._rng.uniform(18, 24):.1f} %",
            "THROTTLE_POS": f"{self._rng.uniform(13, 15):.1f} %",
            "INTAKE_TEMP": f"{self._rng.randint(28, 32)} °C",
        }
        return {n: base.get(n, "-") for n in names}

    # -- effacement --------------------------------------------------------

    def clear_dtcs(self) -> bool:
        """Vide vraiment les listes. Les codes permanents ne sont pas effacés (comme en réel)."""
        self._state["stored"] = []
        self._state["pending"] = []
        self._state["freeze"] = None
        self._save()
        return True
