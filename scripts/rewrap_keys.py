"""Rechiffre les clés des tenants avec le fournisseur de clé maître configuré (AWS KMS).

    uv run python scripts/rewrap_keys.py --admin-url postgresql://… [--apply]

Source : la clé maître locale `SECRETS_MASTER_KEY`. Cible : le fournisseur configuré
(`KMS_PROVIDER=aws`, `AWS_KMS_KEY_ID`…). Sans `--apply`, simulation : rien n'est écrit.
Ensuite, retirer `SECRETS_MASTER_KEY` de la configuration. Voir docs/INSTALLATION.md.
"""

import argparse
import base64
import sys

import psycopg

from autorepair_core import get_settings
from autorepair_core.secrets import key_provider_from_settings
from autorepair_core.secrets.keys import LocalKeyProvider
from autorepair_core.secrets.rewrap import RewrapError, rewrap_keys


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--admin-url", required=True, help="base, rôle d'administration")
    parser.add_argument("--apply", action="store_true", help="écrire (sinon : simulation)")
    args = parser.parse_args()

    settings = get_settings()
    if settings.secrets_master_key is None:
        sys.exit("SECRETS_MASTER_KEY manquante : c'est la clé source.")
    source = LocalKeyProvider(base64.b64decode(settings.secrets_master_key.get_secret_value()))
    target = key_provider_from_settings(settings)
    if target.name == source.name:
        sys.exit("Fournisseur cible local : configurer KMS_PROVIDER=aws et la clé KMS.")
    print(f"Source : {source.name} ({source.key_ref}) → cible : {target.name} ({target.key_ref})")
    try:
        with psycopg.connect(args.admin_url) as conn:
            report = rewrap_keys(conn, source, target, dry_run=not args.apply)
    except RewrapError as exc:
        sys.exit(f"Arrêt, rien n'est modifié : {exc}")
    verb = "rechiffrées" if args.apply else "à rechiffrer (simulation)"
    print(f"  {report.rewrapped} clé(s) {verb}, {report.already_on_target} déjà sur la cible")
    if not args.apply:
        print("Relancer avec --apply pour écrire.")


if __name__ == "__main__":
    main()
