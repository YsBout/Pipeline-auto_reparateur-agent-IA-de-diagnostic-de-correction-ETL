"""Accès à PostgreSQL avec contexte de tenant fixé par transaction (chapitre 7).

Chaque bloc `async with db.tenant(...)` ouvre une transaction et y fixe `app.tenant_id` et
`app.user_id` en portée locale : le contexte disparaît au commit et ne fuit jamais d'une
connexion du pool à la suivante.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection, AsyncCursor
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

Connection = AsyncConnection[DictRow]


async def _configure(conn: AsyncConnection[Any]) -> None:
    conn.row_factory = dict_row


class Database:
    def __init__(self, url: str, *, min_size: int = 1, max_size: int = 10) -> None:
        self._pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
            url, min_size=min_size, max_size=max_size, open=False, configure=_configure
        )

    async def open(self) -> None:
        await self._pool.open(wait=True)

    async def close(self) -> None:
        await self._pool.close()

    @asynccontextmanager
    async def tenant(
        self, tenant_id: UUID, user_id: UUID | None = None
    ) -> AsyncIterator[Connection]:
        """Transaction limitée à un tenant, au nom d'un utilisateur ou du système."""
        async with self._transaction(tenant_id, user_id) as conn:
            yield conn

    @asynccontextmanager
    async def user(self, user_id: UUID) -> AsyncIterator[Connection]:
        """Transaction sans tenant : l'utilisateur ne voit que ses propres données."""
        async with self._transaction(None, user_id) as conn:
            yield conn

    @asynccontextmanager
    async def anonymous(self) -> AsyncIterator[Connection]:
        """Transaction sans contexte : seules les fonctions `security definer` prévues
        pour l'authentification y renvoient des données."""
        async with self._transaction(None, None) as conn:
            yield conn

    @asynccontextmanager
    async def _transaction(
        self, tenant_id: UUID | None, user_id: UUID | None
    ) -> AsyncIterator[Connection]:
        async with self._pool.connection() as conn, conn.transaction():
            await set_context(conn, tenant_id=tenant_id, user_id=user_id)
            yield conn


async def set_context(
    conn: AsyncConnection[Any], *, tenant_id: UUID | None, user_id: UUID | None
) -> None:
    await conn.execute(
        "select set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true)",
        (str(tenant_id) if tenant_id else "", str(user_id) if user_id else ""),
    )


async def fetch_one(cur: AsyncCursor[DictRow]) -> DictRow:
    """Ligne unique attendue (INSERT ... RETURNING, agrégat) : son absence est un bogue."""
    row = await cur.fetchone()
    if row is None:
        raise RuntimeError("la requête n'a renvoyé aucune ligne")
    return row
