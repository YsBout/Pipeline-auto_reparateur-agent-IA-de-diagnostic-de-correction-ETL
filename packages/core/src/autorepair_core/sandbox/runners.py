"""Exécuteurs de sandbox. E2B en production : micro-VM neuve, sans réseau, détruite après usage."""

import asyncio
import json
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
        process = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-c", RUNNER_SOURCE,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(json.dumps(job, default=str).encode()), self._timeout
            )
        except TimeoutError as exc:
            process.kill()
            raise SandboxError("durée maximale dépassée") from exc
        if process.returncode != 0:
            raise SandboxError(stderr.decode(errors="replace")[-2000:])
        return _report(stdout.decode())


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
