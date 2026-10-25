"""Rechiffrement des clés des tenants d'un fournisseur de clé maître à un autre (chapitre 8).

Chaque tenant a ses clés de données, chiffrées par la clé maître. Passer de la clé locale à
AWS KMS (ou d'une clé KMS à une autre) ne demande que de rechiffrer ces clés de données : les
secrets eux-mêmes, chiffrés par les clés de données, ne changent pas. Tout se fait dans une
seule transaction : en cas d'échec, rien n'est modifié. Outil d'exploitation, lancé avec le
rôle d'administration de la base (il parcourt tous les tenants).
"""

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import psycopg

from autorepair_core.secrets.keys import KeyProvider
from autorepair_core.secrets.store import _key_context


@dataclass
class RewrapReport:
    rewrapped: int = 0
    already_on_target: int = 0
    # Clés chiffrées par un fournisseur qui n'est ni la source ni la cible.
    foreign: list[str] = field(default_factory=list)


def rewrap_keys(
    conn: psycopg.Connection[Any],
    source: KeyProvider,
    target: KeyProvider,
    *,
    dry_run: bool,
    tenant_ids: list[UUID] | None = None,
) -> RewrapReport:
    """Rechiffre avec `target` toutes les clés de tenant chiffrées par `source`. Refuse tout
    s'il reste des clés d'un troisième fournisseur, pour ne pas laisser un coffre mixte."""
    report = RewrapReport()
    with conn.transaction(force_rollback=dry_run):
        rows = conn.execute(
            "select tenant_id, version, provider, key_ref, wrapped_key from app.tenant_keys "
            "where %(all)s or tenant_id = any(%(ids)s) order by tenant_id, version for update",
            {"all": tenant_ids is None, "ids": tenant_ids or []},
        ).fetchall()
        for tenant_id, version, provider, key_ref, _wrapped in rows:
            if (provider, key_ref) == (target.name, target.key_ref):
                report.already_on_target += 1
            elif (provider, key_ref) != (source.name, source.key_ref):
                report.foreign.append(f"{tenant_id} v{version} : {provider} ({key_ref})")
        if report.foreign:
            raise RewrapError(
                "clés chiffrées par un autre fournisseur que la source : "
                + "; ".join(report.foreign[:5])
            )
        for tenant_id, version, provider, key_ref, wrapped in rows:
            if (provider, key_ref) != (source.name, source.key_ref):
                continue
            context = _key_context(tenant_id, version)
            data_key = source.unwrap(bytes(wrapped), context)
            conn.execute(
                "update app.tenant_keys set provider = %s, key_ref = %s, wrapped_key = %s "
                "where tenant_id = %s and version = %s",
                (target.name, target.key_ref, target.wrap(data_key, context), tenant_id, version),
            )
            report.rewrapped += 1
    return report


class RewrapError(RuntimeError):
    pass
