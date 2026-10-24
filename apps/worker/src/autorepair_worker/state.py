"""Ressources du worker, ouvertes au démarrage de l'application."""

from dataclasses import dataclass

from autorepair_core.agent.submit import Submitter
from autorepair_core.db import Database
from autorepair_core.fixes.repository import WorkspaceProvider
from autorepair_core.llm.gateway import Gateway
from autorepair_core.notifications.senders import Sender
from autorepair_core.sandbox.runners import SandboxRunner
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.archive import Archive


@dataclass
class Resources:
    db: Database
    workspaces: WorkspaceProvider
    sandbox: SandboxRunner
    submitter: Submitter | None = None
    gateway: Gateway | None = None
    secrets: SecretStore | None = None
    sender: Sender | None = None
    app_url: str | None = None
    # Copie WORM du journal d'audit (F-33) ; absente en développement par défaut.
    archive: Archive | None = None


_resources: Resources | None = None


def set_resources(resources: Resources | None) -> None:
    global _resources
    _resources = resources


def get() -> Resources:
    if _resources is None:
        raise RuntimeError("ressources non initialisées : le worker n'a pas démarré")
    return _resources
