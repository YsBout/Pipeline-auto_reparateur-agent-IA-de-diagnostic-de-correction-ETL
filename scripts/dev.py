"""Lance tous les services de développement dans un seul terminal, sous tout système.

    uv run python scripts/dev.py              API, worker, Inngest et interface web
    uv run python scripts/dev.py api web      seulement certains services

Chaque ligne est préfixée du service qui l'écrit. Ctrl+C arrête tout. Avant de lancer l'API ou
le worker, les migrations en attente sont appliquées à Supabase local : une base restée sur une
ancienne version refuserait sinon les nouvelles données (un fournisseur LLM ajouté, par exemple).
"""

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVICES = {
    "api": ["uv", "run", "uvicorn", "autorepair_api.main:app", "--reload", "--port", "8000"],
    "worker": ["uv", "run", "uvicorn", "autorepair_worker.main:app", "--reload", "--port", "8001"],
    "inngest": ["pnpm", "inngest:dev"],
    "web": ["pnpm", "--filter", "@autorepair/web", "dev"],
}
COLORS = {"api": "36", "worker": "35", "inngest": "33", "web": "32"}


def _command(argv: list[str]) -> list[str]:
    # Sous Windows, pnpm et uv sont des `.cmd` ou `.exe` : on prend le chemin complet.
    executable = shutil.which(argv[0])
    if executable is None:
        sys.exit(f"{argv[0]} introuvable : lancez d'abord l'installation")
    return [executable, *argv[1:]]


def _relay(name: str, process: subprocess.Popen[bytes]) -> None:
    color = COLORS[name] if sys.stdout.isatty() else ""
    prefix = f"\033[{color}m{name:>7}\033[0m │ " if color else f"{name:>7} │ "
    # Lu en octets puis décodé en UTF-8 : sous Windows, l'encodage de la console (cp1252)
    # abîmerait sinon les sorties des services.
    for raw in process.stdout or []:
        sys.stdout.write(prefix + raw.decode("utf-8", errors="replace"))
        sys.stdout.flush()


def _apply_migrations() -> None:
    """Migrations en attente sur Supabase local ; jamais de remise à zéro de la base."""
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        return
    result = subprocess.run(  # noqa: S603 (commande fixe du projet)
        [pnpm, "--silent", "supabase", "migration", "up"],
        cwd=ROOT,
        capture_output=True,
        timeout=180,
        check=False,
    )
    if result.returncode == 0:
        print("✓ base à jour : migrations en attente appliquées")
        return
    # Supabase arrêté, ou PostgreSQL fourni à part : on prévient sans bloquer.
    print(
        "! migrations non appliquées (Supabase local arrêté ?) : "
        "démarrez-le (scripts\\autorepair.ps1 db-start), puis relancez dev.cmd"
    )


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    wanted = sys.argv[1:] or list(SERVICES)
    unknown = [n for n in wanted if n not in SERVICES]
    if unknown:
        sys.exit(f"services inconnus : {', '.join(unknown)} (choix : {', '.join(SERVICES)})")
    if not (ROOT / ".env").exists():
        sys.exit(".env absent : lancez d'abord l'installation")

    if "api" in wanted or "worker" in wanted:
        _apply_migrations()
        # Réglages ajoutés depuis l'installation (démonstration) : lus au démarrage des services.
        from configure import ensure_dev_defaults

        if ensure_dev_defaults():
            print("✓ .env complété : réglages de la démonstration")

    # Un groupe de processus par service : Ctrl+C arrête aussi les processus qu'il lance.
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    processes: dict[str, subprocess.Popen[bytes]] = {}
    for name in wanted:
        processes[name] = subprocess.Popen(  # noqa: S603 (commandes fixes du projet)
            _command(SERVICES[name]),
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=flags,
            start_new_session=os.name != "nt",
        )
        threading.Thread(target=_relay, args=(name, processes[name]), daemon=True).start()
    print(
        "API http://127.0.0.1:8000/docs · interface http://localhost:3000 · "
        "Inngest http://127.0.0.1:8288 — Ctrl+C pour tout arrêter"
    )

    try:
        while all(p.poll() is None for p in processes.values()):
            time.sleep(0.5)
        stopped = [n for n, p in processes.items() if p.poll() is not None]
        print(f"service arrêté : {', '.join(stopped)} ; arrêt des autres")
    except KeyboardInterrupt:
        pass
    finally:
        # Un second Ctrl+C (souvent relayé par uv) ne doit pas interrompre l'arrêt.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for process in processes.values():
            if process.poll() is None:
                if os.name == "nt":
                    process.send_signal(getattr(signal, "CTRL_BREAK_EVENT", signal.SIGTERM))
                else:
                    # Comme un Ctrl+C dans le terminal du service : uvicorn et Next.js
                    # s'arrêtent proprement, enfants compris.
                    os.killpg(process.pid, signal.SIGINT)
        deadline = time.monotonic() + 10
        for process in processes.values():
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)


if __name__ == "__main__":
    main()
