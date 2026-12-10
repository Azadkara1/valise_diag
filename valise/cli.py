"""Interface en ligne de commande : menu rich + sous-commandes.

    python -m valise.cli --profile clio3 --sim "P0420" scan
    python -m valise.cli --profile clio3 --sim "P0420" clear
    python -m valise.cli --profile clio3 --sim "P0420" history
    python -m valise.cli                      # menu interactif
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from . import ROOT_DIR, __version__, dtc, ports
from .connection import (
    LIVE_PIDS,
    PID_LABELS_FR,
    Backend,
    BackendError,
    NoAdapterError,
    ObdBackend,
    SimBackend,
)
from .db import Database, SessionRecord
from .profiles import Profile, ProfileError, list_profiles, load_profile

SIM_SCENARIO_CHOICES = ["aucun défaut", "P0420", "P0171 + P0300"]
KIND_SHORT_FR = {"stored": "stocké", "pending": "en attente", "permanent": "permanent"}

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_NO_ADAPTER = 3


@dataclass
class Context:
    console: Console
    profile: Profile
    sim: str | None
    sim_reset: bool
    port: str | None
    data_dir: Path
    debug: bool

    @property
    def is_sim(self) -> bool:
        return self.sim is not None

    @property
    def db_path(self) -> Path:
        # Base séparée pour la simulation : on ne mélange pas du faux dans
        # l'historique d'un vrai véhicule.
        return self.data_dir / ("valise_sim.db" if self.is_sim else "valise.db")

    def make_backend(self) -> Backend:
        if self.is_sim:
            return SimBackend(
                self.sim,
                state_path=self.data_dir / "sim_state.json",
                profile_id=self.profile.id,
                reset=self.sim_reset,
            )
        return ObdBackend(self.port, debug=self.debug)

    def open_db(self) -> Database:
        return Database(self.db_path)


# --------------------------------------------------------------------------
# Affichage
# --------------------------------------------------------------------------


def print_header(ctx: Context, backend: Backend | None = None) -> None:
    p = ctx.profile
    source = backend.name if backend else ("simulation" if ctx.is_sim else "dongle réel")
    ctx.console.print(
        f"[bold]{escape(p.nom)}[/bold] — année : {p.annee_affichee} — "
        f"carburant : {escape(p.carburant_affiche)} — source : {escape(source)}"
    )
    ctx.console.print(f"[dim]Limites OBD-II : {escape(p.limites_obd)}[/dim]")
    if backend and backend.notice:
        ctx.console.print(f"[yellow]{escape(backend.notice)}[/yellow]")


def freeze_table(values: dict[str, str]) -> Table:
    table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    table.add_column("Paramètre")
    table.add_column("Valeur")
    for pid, value in values.items():
        table.add_row(escape(PID_LABELS_FR.get(pid, pid)), escape(value))
    return table


def render_scan(ctx: Context, result: dtc.ScanResult) -> None:
    console = ctx.console
    if result.vin:
        console.print(f"VIN : {escape(result.vin)}")
    freeze = result.freeze_frame

    for kind in dtc.KINDS:
        title = dtc.KIND_LABELS_FR[kind]
        available = {"stored": True, "pending": result.pending_available,
                     "permanent": result.permanent_available}[kind]
        entries = [e for e in result.entries if e.kind == kind]
        if not available:
            console.print(f"\n[bold]{title}[/bold] : [dim]non disponible sur ce véhicule[/dim]")
            continue
        if not entries:
            console.print(f"\n[bold]{title}[/bold] : [green]aucun[/green]")
            continue
        table = Table(title=title, title_justify="left", header_style="bold")
        table.add_column("Code", no_wrap=True)
        table.add_column("Libellé", overflow="fold")
        table.add_column("Freeze frame", no_wrap=True)
        for e in entries:
            has_ff = freeze is not None and freeze.dtc == e.code
            table.add_row(e.code, escape(e.label), "oui (ci-dessous)" if has_ff else "non")
        console.print()
        console.print(table)

    if result.is_empty:
        console.print("\n[green]Aucun code défaut.[/green]")
        return

    console.print()
    if freeze is None:
        console.print("[dim]Aucune freeze frame disponible.[/dim]")
        return
    title = f"Freeze frame (déclenchée par {freeze.dtc or 'code inconnu'})"
    console.print(Panel(freeze_table(freeze.values), title=escape(title), title_align="left"))
    if freeze.dtc and freeze.dtc not in result.codes("stored") + result.codes("pending") + result.codes("permanent"):
        console.print("[yellow]Le code déclencheur de cette freeze frame n'est pas dans les listes ci-dessus.[/yellow]")


def format_history_codes(rec: SessionRecord) -> str:
    lines = [f"{code} ({KIND_SHORT_FR.get(kind, kind)})" for kind, code, _ in rec.dtcs]
    if not lines and rec.command == "scan":
        lines.append("aucun code")
    for dtc_code, _values in rec.freeze_frames:
        lines.append(f"freeze frame ({dtc_code or '?'})")
    if rec.clear:
        c = rec.clear
        before = ", ".join(c["codes_before"]) or "aucun"
        left = ", ".join(c["remaining_after"]) or "aucun"
        state = "OK" if c["success"] else "ÉCHEC"
        lines.append(f"EFFACEMENT {state} — avant : {before} ; restant : {left}")
        if c["permanent_after"]:
            lines.append(f"permanents non effaçables : {', '.join(c['permanent_after'])}")
    return "\n".join(escape(line) for line in lines)


# --------------------------------------------------------------------------
# Actions
# --------------------------------------------------------------------------


def _vehicle_id(ctx: Context, db: Database, result: dtc.ScanResult) -> int:
    """Véhicule du profil courant ; en réel, retient le dernier VIN lu dans la voiture."""
    vehicle_id = db.get_or_create_vehicle(ctx.profile.id, ctx.profile.nom)
    if result.vin and not ctx.is_sim:
        db.set_vehicle_vin(vehicle_id, result.vin)
    return vehicle_id


def action_scan(ctx: Context, backend: Backend) -> int:
    print_header(ctx, backend)
    result = dtc.scan(backend, marque=ctx.profile.marque)
    with ctx.open_db() as db:
        dtc.record_scan(db, backend.name, _vehicle_id(ctx, db, result), "scan", result)
    render_scan(ctx, result)
    return EXIT_OK


def action_freeze(ctx: Context, backend: Backend) -> int:
    print_header(ctx, backend)
    frame = backend.read_freeze_frame(0)
    if frame is None:
        ctx.console.print("\n[dim]Aucune freeze frame disponible.[/dim]")
        return EXIT_OK
    if frame.dtc:
        label = dtc.describe(frame.dtc, marque=ctx.profile.marque)
        ctx.console.print(f"\n{escape(frame.dtc)} : {escape(label)}")
    ctx.console.print(
        Panel(
            freeze_table(frame.values),
            title=escape(f"Freeze frame (déclenchée par {frame.dtc or 'code inconnu'})"),
            title_align="left",
        )
    )
    return EXIT_OK


def action_ports(console: Console) -> int:
    """Liste les ports série du PC et dit lequel serait ouvert automatiquement.

    Ne touche ni au véhicule ni à la base : aucune connexion n'est tentée.
    Code de sortie 3 si aucun port CH340 n'est reconnu (comme une connexion
    sans adaptateur), pour servir de test rapide avant un scan.
    """
    found = ports.list_serial_ports()
    if not found:
        console.print("[red]Aucun port série détecté sur ce PC.[/red]")
        console.print(
            "[dim]L'adaptateur est alimenté par la prise OBD : branchez-le sur la voiture, "
            "mettez le contact, puis l'USB sur le PC. Si rien n'apparaît ensuite, le pilote "
            "CH340 manque (à vérifier dans le Gestionnaire de périphériques).[/dim]"
        )
        return EXIT_NO_ADAPTER

    table = Table(header_style="bold")
    table.add_column("Port", no_wrap=True)
    table.add_column("Description", overflow="fold")
    table.add_column("VID:PID", no_wrap=True)
    table.add_column("Adaptateur", no_wrap=True)
    for p in found:
        table.add_row(p.device, escape(p.description or "-"), p.vid_pid,
                      "CH340 (reconnu)" if p.is_ch340 else "non reconnu")
    console.print(table)

    adapters = ports.find_adapters()
    if adapters:
        console.print(f"\n[green]Ouvert automatiquement : {adapters[0].device}[/green]")
        return EXIT_OK
    console.print(
        f"\n[yellow]Aucun port CH340 (VID 1A86). Si votre adaptateur est dans la liste, "
        f"désignez-le : --port {found[0].device}[/yellow]"
    )
    return EXIT_NO_ADAPTER


def action_clear(ctx: Context, backend: Backend) -> int:
    console = ctx.console
    print_header(ctx, backend)
    result = dtc.scan(backend, marque=ctx.profile.marque)

    if not result.clearable_codes:
        console.print("\n[green]Aucun code stocké ni en attente : rien à effacer.[/green]")
        if result.codes("permanent"):
            console.print(
                "Codes permanents présents (non effaçables) : "
                + escape(", ".join(result.codes("permanent")))
            )
        return EXIT_OK

    render_scan(ctx, result)
    console.print()
    console.print(Panel(escape(dtc.CLEAR_WARNING), title="ATTENTION", border_style="red"))
    try:
        answer = console.input(
            f"Tapez [bold]{dtc.CLEAR_CONFIRM_WORD}[/bold] pour confirmer "
            "(toute autre saisie annule) : "
        )
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip() != dtc.CLEAR_CONFIRM_WORD:
        console.print("\n[yellow]Effacement annulé. Rien n'a été modifié.[/yellow]")
        return EXIT_FAIL

    # Sauvegarde AVANT effacement (si elle échoue, on n'efface pas), effacement
    # (mode 04), puis relecture de contrôle : tout est dans dtc.clear_with_backup.
    with ctx.open_db() as db:
        outcome, _ = dtc.clear_with_backup(backend, db, _vehicle_id(ctx, db, result), result)
    console.print("\n[dim]Codes et freeze frame sauvegardés dans l'historique.[/dim]")

    if outcome.success:
        console.print("[bold green]Codes effacés.[/bold green] Relancez « scan » pour vérifier.")
    elif outcome.accepted:
        console.print(
            "[bold yellow]Commande acceptée mais il reste des codes : "
            f"{escape(', '.join(outcome.remaining))}[/bold yellow]\n"
            "Contact mis et moteur à l'arrêt ? Certains calculateurs refusent l'effacement moteur tournant."
        )
    else:
        console.print("[bold red]Le calculateur n'a pas acquitté la commande d'effacement.[/bold red]")
    if outcome.permanent:
        console.print(
            "Codes permanents toujours présents (normal, ils ne s'effacent pas) : "
            + escape(", ".join(outcome.permanent))
        )
    return EXIT_OK if outcome.success else EXIT_FAIL


def action_live(ctx: Context, backend: Backend, interval: float = 1.0, count: int | None = None) -> int:
    print_header(ctx, backend)
    names = list(LIVE_PIDS)

    def make_table(values: dict[str, str]) -> Table:
        table = Table(title="Données en direct (Ctrl+C pour arrêter)", header_style="bold")
        table.add_column("Paramètre")
        table.add_column("Valeur")
        for name in names:
            table.add_row(escape(LIVE_PIDS[name]), escape(values.get(name, "-")))
        return table

    shown = 0
    try:
        with Live(make_table({}), console=ctx.console, refresh_per_second=4) as live:
            while count is None or shown < count:
                live.update(make_table(backend.read_live(names)))
                shown += 1
                if count is None or shown < count:
                    time.sleep(interval)
    except KeyboardInterrupt:
        ctx.console.print("\n[dim]Arrêt de l'affichage en direct.[/dim]")
    return EXIT_OK


def action_history(ctx: Context) -> int:
    console = ctx.console
    with ctx.open_db() as db:
        vehicle = db.find_vehicle(ctx.profile.id)
        console.print(f"[bold]{escape(ctx.profile.nom)}[/bold] — historique "
                      f"({'simulation' if ctx.is_sim else 'véhicule réel'})")
        if vehicle is None:
            console.print("[dim]Aucune session enregistrée pour ce véhicule.[/dim]")
            return EXIT_OK
        if vehicle["vin"]:
            console.print(f"VIN : {escape(vehicle['vin'])}")
        records = db.history(vehicle["id"])

    if not records:
        console.print("[dim]Aucune session enregistrée pour ce véhicule.[/dim]")
        return EXIT_OK
    table = Table(header_style="bold")
    table.add_column("Session", justify="right", no_wrap=True)
    table.add_column("Date", no_wrap=True)
    table.add_column("Commande", no_wrap=True)
    table.add_column("Source", no_wrap=True)
    table.add_column("Codes / événements", overflow="fold")
    for rec in records:
        table.add_row(
            str(rec.id),
            rec.started_at[:16].replace("T", " "),
            rec.command,
            escape(rec.source),
            format_history_codes(rec),
        )
    console.print(table)
    return EXIT_OK


# --------------------------------------------------------------------------
# Menu interactif
# --------------------------------------------------------------------------


def choose_profile(console: Console) -> Profile:
    profiles = list_profiles()
    if not profiles:
        raise ProfileError("aucun profil dans le dossier profiles/.")
    console.print("\n[bold]Véhicules[/bold]")
    for i, p in enumerate(profiles, 1):
        console.print(f"  {i}. {escape(p.nom)}  [dim]({p.id})[/dim]")
    choice = Prompt.ask("Votre choix", choices=[str(i) for i in range(1, len(profiles) + 1)],
                        console=console)
    return profiles[int(choice) - 1]


def choose_source(console: Console) -> str | None:
    """None = dongle réel, sinon le texte du scénario de simulation."""
    console.print("\n[bold]Source[/bold]\n  1. Dongle ELM327 réel\n  2. Simulation")
    if Prompt.ask("Votre choix", choices=["1", "2"], console=console) == "1":
        return None
    for i, s in enumerate(SIM_SCENARIO_CHOICES, 1):
        console.print(f"  {i}. {s}")
    idx = Prompt.ask("Scénario", choices=[str(i) for i in range(1, len(SIM_SCENARIO_CHOICES) + 1)],
                     console=console)
    return SIM_SCENARIO_CHOICES[int(idx) - 1]


def run_menu(args: argparse.Namespace, console: Console) -> int:
    profile = load_profile(args.profile) if args.profile else choose_profile(console)
    sim = args.sim if args.sim is not None else choose_source(console)
    ctx = Context(console, profile, sim, args.sim_reset, args.port, args.data_dir, args.debug)

    backend = ctx.make_backend()
    backend.connect()
    try:
        while True:
            console.print(
                f"\n[bold]Valise OBD-II — {escape(profile.nom)}[/bold]\n"
                "  1. Scanner les codes défaut (scan)\n"
                "  2. Freeze frame\n"
                "  3. Effacer les codes (clear)\n"
                "  4. Historique\n"
                "  5. Données en direct (live)\n"
                "  0. Quitter"
            )
            choice = Prompt.ask("Votre choix", choices=["0", "1", "2", "3", "4", "5"], console=console)
            if choice == "0":
                return EXIT_OK
            if choice == "1":
                action_scan(ctx, backend)
            elif choice == "2":
                action_freeze(ctx, backend)
            elif choice == "3":
                action_clear(ctx, backend)
            elif choice == "4":
                action_history(ctx)
            elif choice == "5":
                action_live(ctx, backend)
    finally:
        backend.close()


# --------------------------------------------------------------------------
# Point d'entrée
# --------------------------------------------------------------------------


def default_data_dir() -> Path:
    env = os.environ.get("VALISE_DATA_DIR")
    return Path(env) if env else ROOT_DIR / "var"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m valise.cli",
        description="Valise de diagnostic OBD-II : lecture et effacement des codes défaut.",
        epilog="Sans sous-commande, un menu interactif est proposé.",
    )
    parser.add_argument("--version", action="version", version=f"valise {__version__}")
    try:  # la liste vient de profiles/ : pas de liste figée dans le code
        known = ", ".join(p.id for p in list_profiles()) or "aucun"
    except ProfileError:
        known = "voir le dossier profiles/"
    parser.add_argument("-p", "--profile", help=f"identifiant du profil ({known})")
    parser.add_argument("--sim", metavar="SCENARIO",
                        help="mode simulation, sans dongle : « aucun défaut », « P0420 », « P0171 + P0300 »")
    parser.add_argument("--sim-reset", action="store_true",
                        help="restaure l'état initial du scénario de simulation (annule les effacements)")
    parser.add_argument("--port", help="port COM de l'adaptateur (ex. COM4), sinon détection CH340")
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="dossier des bases SQLite et de l'état de simulation "
                             "(défaut : $VALISE_DATA_DIR ou ./var)")
    parser.add_argument("--debug", action="store_true", help="affiche les traces d'erreur et les logs python-obd")

    sub = parser.add_subparsers(dest="command", metavar="commande")
    sub.add_parser("scan", help="lit les codes défaut (stockés, en attente, permanents) et la freeze frame")
    sub.add_parser("freeze", help="affiche la freeze frame (mode 02)")
    sub.add_parser("clear", help="efface les codes défaut (mode 04), après confirmation")
    sub.add_parser("history", help="historique des sessions d'un véhicule")
    sub.add_parser("ports", help="liste les ports série et l'adaptateur détecté (sans --profile)")
    live = sub.add_parser("live", help="données moteur en direct")
    live.add_argument("--interval", type=float, default=1.0, help="secondes entre deux relevés")
    live.add_argument("--count", type=int, default=None, help="nombre de relevés (défaut : jusqu'à Ctrl+C)")
    return parser


def run(args: argparse.Namespace, console: Console) -> int:
    if args.data_dir is None:
        args.data_dir = default_data_dir()

    if args.command is None:
        return run_menu(args, console)

    if args.command == "ports":  # diagnostic du PC : ni profil, ni véhicule
        return action_ports(console)

    if not args.profile:
        if args.command == "history":
            return history_all(args, console)
        known = ", ".join(p.id for p in list_profiles())
        console.print(f"[red]Erreur : option --profile requise (profils : {known}).[/red]")
        return EXIT_USAGE

    profile = load_profile(args.profile)
    ctx = Context(console, profile, args.sim, args.sim_reset, args.port, args.data_dir, args.debug)

    if args.command == "history":
        return action_history(ctx)

    with ctx.make_backend() as backend:
        if args.command == "scan":
            return action_scan(ctx, backend)
        if args.command == "freeze":
            return action_freeze(ctx, backend)
        if args.command == "clear":
            return action_clear(ctx, backend)
        if args.command == "live":
            return action_live(ctx, backend, args.interval, args.count)
    return EXIT_USAGE


def history_all(args: argparse.Namespace, console: Console) -> int:
    """history sans --profile : un historique par véhicule connu."""
    shown = False
    for profile in list_profiles():
        ctx = Context(console, profile, args.sim, args.sim_reset, args.port, args.data_dir, args.debug)
        if not ctx.db_path.exists():
            continue
        with ctx.open_db() as db:
            if db.find_vehicle(profile.id) is None:
                continue
        console.print()
        action_history(ctx)
        shown = True
    if not shown:
        console.print("[dim]Aucun historique enregistré.[/dim]")
    return EXIT_OK


def _safe_stream(stream) -> None:
    """Évite un UnicodeEncodeError si la sortie est redirigée (cp1252 sous Windows)."""
    try:
        stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass


def main(argv: list[str] | None = None) -> int:
    _safe_stream(sys.stdout)
    _safe_stream(sys.stderr)
    console = Console(highlight=False)
    err = Console(stderr=True, highlight=False)
    args = build_parser().parse_args(argv)
    try:
        return run(args, console)
    except NoAdapterError as exc:
        err.print(f"[bold red]Erreur : {escape(str(exc))}[/bold red]")
        return EXIT_NO_ADAPTER
    except (BackendError, ProfileError) as exc:
        if args.debug:
            raise
        err.print(f"[bold red]Erreur : {escape(str(exc))}[/bold red]")
        return EXIT_FAIL
    except KeyboardInterrupt:
        err.print("\n[yellow]Interrompu.[/yellow]")
        return 130
    except Exception as exc:  # dernier filet : jamais de traceback sans --debug
        if args.debug:
            raise
        err.print(f"[bold red]Erreur inattendue : {escape(str(exc))}[/bold red] "
                  "(relancez avec --debug pour le détail)")
        return EXIT_FAIL


if __name__ == "__main__":
    raise SystemExit(main())
