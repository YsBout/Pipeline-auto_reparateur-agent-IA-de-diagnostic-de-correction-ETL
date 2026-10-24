"""Permissions de base et rôles intégrés (chapitre 2)."""

from enum import StrEnum


class Permission(StrEnum):
    TENANT_DELETE = "tenant:delete"
    DATA_EXPORT = "data:export"
    USERS_MANAGE = "users:manage"
    CONNECTORS_MANAGE = "connectors:manage"
    LLM_MANAGE = "llm:manage"
    POLICIES_MANAGE = "policies:manage"
    FIXES_APPROVE = "fixes:approve"
    DIAGNOSTICS_RUN = "diagnostics:run"
    INCIDENTS_READ = "incidents:read"
    METRICS_READ = "metrics:read"
    AUDIT_READ = "audit:read"
    AUDIT_EXPORT = "audit:export"
    EVENTS_INGEST = "events:ingest"


_READ = {Permission.INCIDENTS_READ, Permission.METRICS_READ}
# Permissions du seul propriétaire : jamais dans un rôle personnalisé.
OWNER_ONLY = frozenset({Permission.TENANT_DELETE, Permission.DATA_EXPORT})

OWNER_ROLE = "owner"

# Clé -> (libellé, permissions). Créés à la création de chaque tenant.
BUILTIN_ROLES: dict[str, tuple[str, frozenset[Permission]]] = {
    OWNER_ROLE: ("Propriétaire", frozenset(Permission)),
    "admin": ("Administrateur", frozenset(set(Permission) - OWNER_ONLY)),
    "validator": (
        "Validateur",
        frozenset({Permission.FIXES_APPROVE, Permission.DIAGNOSTICS_RUN, *_READ}),
    ),
    "reader": ("Lecteur", frozenset(_READ)),
    "auditor": ("Auditeur", frozenset({Permission.AUDIT_READ, Permission.AUDIT_EXPORT})),
}
