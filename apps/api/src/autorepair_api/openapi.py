"""Exporte le schéma OpenAPI, source du client TypeScript généré pour l'interface.

python -m autorepair_api.openapi                     sur la sortie standard
python -m autorepair_api.openapi apps/api/openapi.json   dans un fichier (UTF-8, fins de
                                                     ligne Unix, même sous Windows)
"""

import json
import sys
from pathlib import Path

from autorepair_api.main import app


def main() -> None:
    text = json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
