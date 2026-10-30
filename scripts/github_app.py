"""Crée l'application GitHub du pipeline auto-réparateur et remplit `.env`, en un clic.

    uv run python scripts/github_app.py [--org mon-organisation] [--webhook-url https://…]

Le navigateur s'ouvre sur GitHub avec tous les réglages préremplis (permissions, adresses de
retour) : il suffit de cliquer sur « Create GitHub App ». GitHub revient ensuite sur ce script,
qui écrit l'identifiant, la clé privée et les secrets dans `.env`. Voir docs/SIMULATION.md.
"""

import argparse
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from autorepair_core.git import manifest

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--org", help="organisation GitHub (par défaut : votre compte)")
    parser.add_argument("--name", help="nom de l'App, unique sur GitHub")
    parser.add_argument("--app-url", default="http://localhost:3000", help="adresse de l'interface")
    parser.add_argument("--webhook-url", help="adresse publique de l'API + /v1/webhooks/github")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    hook_host = urlparse(args.webhook_url).hostname if args.webhook_url else None
    if hook_host in {"localhost", "127.0.0.1", "::1"}:
        sys.exit(
            "GitHub refuse un webhook sur localhost : donnez l'adresse publique d'un tunnel "
            "(docs/SIMULATION.md, section 6.5), ou omettez --webhook-url."
        )

    name = args.name or f"autorepair-{secrets.token_hex(3)}"
    state = manifest.new_state()
    redirect = f"http://127.0.0.1:{args.port}/callback"
    app_manifest = manifest.build_manifest(
        name=name, app_url=args.app_url, redirect_url=redirect, webhook_url=args.webhook_url
    )
    page = manifest.form_page(manifest.creation_url(state, args.org), app_manifest).encode()
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: object) -> None:  # pas de journal des requêtes
            return

        def _reply(self, status: int, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if url.path == "/":
                self._reply(200, page)
                return
            if url.path != "/callback":
                self._reply(404, b"introuvable")
                return
            query = parse_qs(url.query)
            if query.get("state", [""])[0] != state:
                self._reply(400, "Retour refusé : état inattendu.".encode())
                return
            try:
                result.update(manifest.convert(query.get("code", [""])[0]))
            except manifest.ManifestError as exc:
                self._reply(502, f"Échec : {exc}".encode())
                done.set()
                return
            self._reply(
                200,
                "<meta charset='utf-8'><body style='font-family:sans-serif;margin:4rem'>"
                "<h1>App GitHub créée</h1><p>Vous pouvez fermer cet onglet et revenir au "
                "terminal.</p></body>".encode(),
            )
            done.set()

    server = HTTPServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    start = f"http://127.0.0.1:{args.port}/"
    print(f"==> Création de l'App GitHub « {name} »")
    print(f"  Le navigateur s'ouvre ; sinon, ouvrez {start}")
    print("  Sur GitHub, cliquez sur « Create GitHub App ».")
    webbrowser.open(start)
    if not done.wait(timeout=900):
        server.shutdown()
        sys.exit("Délai dépassé (15 min) : relancez la commande.")
    server.shutdown()
    if not result:
        sys.exit("La création n'a pas abouti : relancez la commande.")

    manifest.write_env(ENV, result)
    slug = result["GITHUB_APP_SLUG"]
    print(f"  ✓ App créée : https://github.com/apps/{slug}")
    print(f"  ✓ {ENV.name} complété : {', '.join(manifest.ENV_KEYS)}")
    print()
    print("Étapes suivantes :")
    print("  1. Redémarrez les services : make dev (Windows : dev.cmd).")
    print("  2. Interface, Intégrations, onglet Dépôts Git, « Connecter GitHub » :")
    print("     installez l'App sur le seul dépôt de votre pipeline.")
    if not args.webhook_url:
        print("  Sans webhook : les décisions se prennent dans l'interface.")
        print("  Pour celles prises sur GitHub, voir docs/SIMULATION.md, section 6.5.")


if __name__ == "__main__":
    main()
