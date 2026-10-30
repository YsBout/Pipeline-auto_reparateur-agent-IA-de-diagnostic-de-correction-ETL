"""Exécuteurs de sandbox. E2B en production : micro-VM neuve, sans réseau, détruite après usage."""

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Protocol

from autorepair_core.config import Settings
from autorepair_core.sandbox import runner_script
from autorepair_core.sandbox.job import MAX_DURATION_SECONDS

RUNNER_SOURCE = Path(runner_script.__file__).read_text(encoding="utf-8")


class SandboxError(Exception):
    """La sandbox n'a pas pu produire de rapport (démarrage, délai, sortie illisible)."""


class SandboxRunner(Protocol):
    name: str
    image: str

    async def run(self, job: dict[str, Any]) -> dict[str, Any]: ...


def _report(stdout: str) -> dict[str, Any]:
    try:
        report: dict[str, Any] = json.loads(stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise SandboxError("rapport de sandbox illisible") from exc
    return report


class LocalRunner:
    """Sous-processus Python isolé (`-I`). Développement et tests seulement : pas d'isolation
    réseau ni système de fichiers, refusé en production."""

    name = "local"
    image = "local"

    def __init__(self, timeout: float = MAX_DURATION_SECONDS) -> None:
        self._timeout = timeout

    async def run(self, job: dict[str, Any]) -> dict[str, Any]:
        # Sous-processus lancé dans un fil, pas par asyncio : sous Windows, la boucle de
        # `uvicorn --reload` ne sait pas créer de sous-processus (NotImplementedError).
        return await asyncio.to_thread(self._run, json.dumps(job, default=str))

    def _run(self, payload: str) -> dict[str, Any]:
        try:
            # `-X utf8` : sous Windows, stdin et stdout suivent sinon la page de code du poste
            # (cp1252), et le rapport accentué ne se relit plus (UnicodeDecodeError).
            completed = subprocess.run(  # noqa: S603 (interpréteur courant, script du produit)
                [sys.executable, "-I", "-X", "utf8", "-c", RUNNER_SOURCE],
                input=payload.encode(),
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxError("durée maximale dépassée") from exc
        except OSError as exc:
            raise SandboxError(f"sandbox locale impossible à lancer : {exc}") from exc
        if completed.returncode != 0:
            raise SandboxError(completed.stderr.decode(errors="replace")[-2000:])
        return _report(completed.stdout.decode("utf-8"))


class E2BRunner:
    """Sandbox managée E2B (chapitre 6) : une instance neuve par exécution, Internet coupé."""

    name = "e2b"

    def __init__(self, api_key: str, template: str, timeout: int = MAX_DURATION_SECONDS) -> None:
        self._api_key = api_key
        self.image = template
        self._timeout = timeout

    async def run(self, job: dict[str, Any]) -> dict[str, Any]:
        from e2b import AsyncSandbox, CommandExitException  # import tardif : production

        sandbox = await AsyncSandbox.create(
            template=self.image,
            api_key=self._api_key,
            timeout=self._timeout + 60,
            allow_internet_access=False,
        )
        try:
            await sandbox.files.write("/home/user/runner.py", RUNNER_SOURCE)
            await sandbox.files.write("/home/user/job.json", json.dumps(job, default=str))
            result = await sandbox.commands.run(
                "python /home/user/runner.py /home/user/job.json", timeout=self._timeout
            )
        except CommandExitException as exc:
            raise SandboxError(exc.stderr[-2000:]) from exc
        except Exception as exc:
            raise SandboxError(f"exécution E2B impossible : {type(exc).__name__}") from exc
        finally:
            await sandbox.kill()
        return _report(result.stdout)


def runner_from_settings(settings: Settings) -> SandboxRunner:
    if settings.sandbox_provider == "e2b":
        if settings.e2b_api_key is None:
            raise RuntimeError("E2B_API_KEY manquante")
        return E2BRunner(settings.e2b_api_key.get_secret_value(), settings.e2b_template)
    if settings.is_production:
        raise RuntimeError("la sandbox locale est interdite en production")
    return LocalRunner()
