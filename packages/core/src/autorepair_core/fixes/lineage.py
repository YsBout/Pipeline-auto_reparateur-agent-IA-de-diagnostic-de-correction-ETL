"""Rayon d'impact en aval d'un correctif, lu dans le projet dbt (F-17).

Sans lignée d'exécution (OpenLineage, F-31), le dépôt suffit déjà : les `ref()` des modèles
donnent le graphe des tables, et les `exposures` de dbt désignent les tableaux de bord,
applications et analyses qui en dépendent. Tout est lu en lecture seule, sans exécuter Jinja.
"""

import re
from collections import deque
from pathlib import PurePosixPath
from typing import Any

import yaml
from pydantic import BaseModel

from autorepair_core.fixes.workspace import Workspace

_REF = re.compile(
    r"\{\{\s*ref\(\s*['\"](?P<first>[\w.-]+)['\"]\s*(?:,\s*['\"](?P<second>[\w.-]+)['\"]\s*)?"
    r"(?:,[^)]*)?\)\s*\}\}"
)
_DEPENDS_ON_REF = re.compile(
    r"ref\(\s*['\"](?P<first>[\w.-]+)['\"]\s*(?:,\s*['\"](?P<second>[\w.-]+)['\"])?"
)
MAX_LISTED = 50


class Exposure(BaseModel):
    name: str
    type: str | None = None
    owner: str | None = None
    url: str | None = None


class Impact(BaseModel):
    # Modèles modifiés par le correctif, puis tous ceux qui en dépendent, directement ou non.
    changed_models: list[str]
    downstream_models: list[str]
    exposures: list[Exposure]


def _model_name(path: str) -> str:
    return PurePosixPath(path).stem


def _refs(text: str, pattern: re.Pattern[str]) -> set[str]:
    # `ref('package', 'modele')` : le modèle est le second argument.
    return {m["second"] or m["first"] for m in pattern.finditer(text)}


def _graph(workspace: Workspace) -> dict[str, set[str]]:
    """Modèle -> modèles qui le lisent par `ref()`."""
    children: dict[str, set[str]] = {}
    for path in workspace.paths(".sql"):
        model = _model_name(path)
        for parent in _refs(workspace.read(path), _REF):
            children.setdefault(parent, set()).add(model)
    return children


def _exposures(workspace: Workspace) -> list[tuple[Exposure, set[str]]]:
    found: list[tuple[Exposure, set[str]]] = []
    for path in workspace.paths(".yml", ".yaml"):
        text = workspace.read(path)
        if "exposures" not in text:
            continue
        try:
            document: Any = yaml.safe_load(text)
        except yaml.YAMLError:
            continue
        if not isinstance(document, dict) or not isinstance(document.get("exposures"), list):
            continue
        for item in document["exposures"]:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            owner = item.get("owner")
            depends = " ".join(str(d) for d in item.get("depends_on") or [])
            found.append(
                (
                    Exposure(
                        name=str(item["name"])[:200],
                        type=str(item["type"])[:50] if item.get("type") else None,
                        owner=str(owner.get("name") or owner.get("email"))[:200]
                        if isinstance(owner, dict) and (owner.get("name") or owner.get("email"))
                        else None,
                        url=str(item["url"])[:500] if item.get("url") else None,
                    ),
                    _refs(depends, _DEPENDS_ON_REF),
                )
            )
    return found


def downstream(workspace: Workspace, changed_paths: list[str]) -> Impact | None:
    """Ce qui dépend des modèles modifiés ; None hors projet dbt ou sans modèle modifié."""
    if not workspace.is_dbt:
        return None
    changed = sorted(
        {_model_name(p) for p in changed_paths if p.endswith(".sql") and p in workspace}
    )
    if not changed:
        return None
    children = _graph(workspace)
    seen: set[str] = set(changed)
    queue = deque(changed)
    while queue:
        for child in children.get(queue.popleft(), ()):
            if child not in seen:
                seen.add(child)
                queue.append(child)
    reached = seen
    return Impact(
        changed_models=changed,
        downstream_models=sorted(reached - set(changed))[:MAX_LISTED],
        exposures=[e for e, parents in _exposures(workspace) if parents & reached][:MAX_LISTED],
    )
