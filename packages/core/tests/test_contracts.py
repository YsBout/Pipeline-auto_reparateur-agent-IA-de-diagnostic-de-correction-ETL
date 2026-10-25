"""Contrats de données (F-10) : la dérive de schéma signalée avant que le pipeline ne casse."""

import os
import secrets

import psycopg
import pytest
from core_factories import make_tenant
from psycopg import sql

from autorepair_core import contracts, demo
from autorepair_core.contracts import Column, ContractError, compare
from autorepair_core.db import Database
from autorepair_core.notifications import service as notifications
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor


def test_compare_names_each_change() -> None:
    expected = [Column(name="order_id", type="integer"), Column(name="amount", type="numeric")]
    actual = [Column(name="ORDER_ID", type="bigint"), Column(name="amount_ttc", type="numeric")]
    drift = compare(expected, actual)
    assert drift.missing == ["amount"] and drift.added == ["amount_ttc"]
    assert [(c.name, c.expected, c.actual) for c in drift.changed] == [
        ("order_id", "integer", "bigint")
    ]
    assert compare(expected, expected).empty
    assert compare(expected, None).table_missing


async def test_drift_is_detected_once_then_cleared(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    actor = Actor(type="user", id=owner)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    # Source du client : la base de démonstration, rôle en lecture seule, et une table propre
    # à ce test, que l'on fera dériver.
    password = demo.prepare_source(admin_url)
    setup = await demo.prepare_tenant(db, store, tid, owner, admin_url, password)
    table = f"orders_{secrets.token_hex(3)}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(
            sql.SQL(
                "create table {}.{} (order_id integer, amount numeric(10, 2), day date);"
                "grant select on {}.{} to {}"
            ).format(
                sql.Identifier(demo.SCHEMA),
                sql.Identifier(table),
                sql.Identifier(demo.SCHEMA),
                sql.Identifier(table),
                sql.Identifier(demo.READER),
            )
        )

    with pytest.raises(ContractError, match="introuvables"):
        await contracts.capture(db, store, tid, actor, setup.pipeline_id, ["absente"])
    [contract] = await contracts.capture(db, store, tid, actor, setup.pipeline_id, [table])
    assert [c.name for c in contract.columns] == ["order_id", "amount", "day"]
    assert await contracts.check_contracts(db, store, tid) == 0
    assert tid in await contracts.tenants_to_check(db)

    # La source renomme une colonne et change un type : signalé une fois, avant la panne.
    with psycopg.connect(admin_url, autocommit=True) as conn:
        target = sql.Identifier(demo.SCHEMA, table)
        conn.execute(sql.SQL("alter table {} rename column amount to amount_ttc").format(target))
        conn.execute(sql.SQL("alter table {} alter column order_id type bigint").format(target))
    assert await contracts.check_contracts(db, store, tid) == 1
    assert await contracts.check_contracts(db, store, tid) == 0
    [stored] = await contracts.list_contracts(db, tid, owner, setup.pipeline_id)
    assert stored.drift is not None and stored.drift.missing == ["amount"]
    event = next(
        e for e in reversed(await audit.list_events(db, tid, owner))
        if e.action == "contract.drift_detected"
    )  # fmt: skip
    assert event.data["relation"] == table
    message = notifications.render(event.action, event.data, {"pipeline": demo.PIPELINE_NAME}, None)
    assert "- colonne disparue : amount" in message.lines
    assert "- type changé : order_id (integer → bigint)" in message.lines

    # Le contrat est mis à jour : plus de dérive.
    await contracts.capture(db, store, tid, actor, setup.pipeline_id, [table])
    assert await contracts.check_contracts(db, store, tid) == 0
    [stored] = await contracts.list_contracts(db, tid, owner)
    assert stored.drift is None
    assert await contracts.delete_contract(db, tid, actor, stored.id)
    assert await contracts.list_contracts(db, tid, owner) == []
