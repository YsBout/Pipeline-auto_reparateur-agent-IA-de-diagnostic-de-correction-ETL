import secrets
from dataclasses import dataclass
from uuid import uuid4

from autorepair_core.db import Database
from autorepair_core.tenancy import service
from autorepair_core.tenancy.models import Tenant, User


@dataclass
class TenantWithOwner:
    tenant: Tenant
    owner: User


async def make_user(db: Database) -> User:
    user_id = uuid4()
    return await service.ensure_user(db, user_id, f"user-{user_id.hex[:12]}@example.com")


async def make_tenant(db: Database) -> TenantWithOwner:
    owner = await make_user(db)
    slug = f"tenant-{secrets.token_hex(4)}"
    tenant = await service.create_tenant(db, owner.id, f"Tenant {slug}", slug)
    return TenantWithOwner(tenant, owner)
