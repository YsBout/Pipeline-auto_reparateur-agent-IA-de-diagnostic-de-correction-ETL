"""Ressources du worker, ouvertes au démarrage de l'application."""

from dataclasses import dataclass

from autorepair_core.agent.submit import Submitter
from autorepair_core.db import Database
from autorepair_core.fixes.repository import WorkspaceProvider
from autorepair_core.llm.gateway import Gateway
from autorepair_core.sandbox.runners import SandboxRunner


@dataclass
class Resources:
    db: Database
    workspaces: WorkspaceProvider
    sandbox: SandboxRunner
    submitter: Submitter | None = None
    gateway: Gateway | None = None


_resources: Resources | None = None


def set_resources(resources: Resources | None) -> None:
    global _resources
    _resources = resources


def get() -> Resources:
    if _resources is None:
        raise RuntimeError("ressources non initialisées : le worker n'a pas démarré")
    return _resources
