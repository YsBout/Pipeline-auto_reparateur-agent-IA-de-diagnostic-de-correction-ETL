"""Copie en lecture seule du dépôt d'un pipeline, et diff des modifications proposées."""

import difflib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath


@dataclass(frozen=True)
class FileChange:
    path: str
    before: str | None
    after: str

    def diff(self) -> str:
        before = [] if self.before is None else self.before.splitlines(keepends=True)
        after = self.after.splitlines(keepends=True)
        return "".join(
            difflib.unified_diff(
                before,
                after,
                fromfile="/dev/null" if self.before is None else f"a/{self.path}",
                tofile=f"b/{self.path}",
            )
        )


class Workspace:
    """Fichiers du dépôt (chemin relatif -> contenu). L'agent ne les modifie jamais :
    il produit des `FileChange`, livrés ensuite sous forme de branche et de Pull Request."""

    def __init__(
        self, files: Mapping[str, str], *, branch: str | None = None, revision: str | None = None
    ) -> None:
        self._files = dict(files)
        # Branche et commit lus : base de la future Pull Request.
        self.branch = branch
        self.revision = revision

    def __contains__(self, path: object) -> bool:
        return path in self._files

    def read(self, path: str) -> str:
        return self._files[path]

    def paths(self, *suffixes: str) -> Iterator[str]:
        for path in sorted(self._files):
            if not suffixes or path.endswith(suffixes):
                yield path

    @property
    def is_dbt(self) -> bool:
        return any(PurePosixPath(p).name == "dbt_project.yml" for p in self._files)

    def find_model(self, name: str | None) -> str | None:
        """Fichier SQL d'un modèle ou d'une table (`schema.table` accepté), s'il est unique."""
        if not name:
            return None
        stem = name.strip('"').split(".")[-1].lower()
        matches = [p for p in self.paths(".sql") if PurePosixPath(p).stem.lower() == stem]
        return matches[0] if len(matches) == 1 else None
