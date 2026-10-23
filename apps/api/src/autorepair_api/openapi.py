"""Exporte le schéma OpenAPI, source du client TypeScript généré pour l'interface."""

import json
import sys

from autorepair_api.main import app


def main() -> None:
    json.dump(app.openapi(), sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
