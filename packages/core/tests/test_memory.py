import pytest
from core_factories import make_tenant

from autorepair_core.agent import memory
from autorepair_core.db import Connection, Database


async def _remember(
    conn: Connection, signature: str, subcategory: str | None = "date_format", **kw: object
) -> None:
    await memory.remember(
        conn,
        incident_id=None,
        signature=signature,
        category=str(kw.pop("category", "format")),
        subcategory=subcategory,
        summary=f"souvenir {signature}",
        fix={"rule_id": "fix.date_format"},
        outcome=kw.pop("outcome", "fixed"),  # type: ignore[arg-type]
        **kw,  # type: ignore[arg-type]
    )


async def test_recall_ranks_signature_then_subcategory_then_category(db: Database) -> None:
    created = await make_tenant(db)
    async with db.tenant(created.tenant.id) as conn:
        await _remember(conn, "sig-cat", subcategory="number_format")
        await _remember(conn, "sig-sub")
        await _remember(conn, "sig-exact")
        await _remember(conn, "sig-other", category="schema", subcategory="column_missing")

        found = await memory.recall(
            conn, signature="sig-exact", category="format", subcategory="date_format"
        )

    assert [(r.memory.signature, r.match, r.score) for r in found] == [
        ("sig-exact", "signature", 1.0),
        ("sig-sub", "subcategory", 0.6),
        ("sig-cat", "category", 0.3),
    ]


async def test_failed_rejected_and_disowned_fixes_are_not_recalled(
    db: Database, admin_url: str
) -> None:
    created = await make_tenant(db)
    async with db.tenant(created.tenant.id) as conn:
        await _remember(conn, "sig", outcome="failed")
        await _remember(conn, "sig", outcome="rejected")
        await _remember(conn, "sig")
        await conn.execute(
            "update app.incident_memories set feedback = 'bad' where outcome = 'fixed'"
        )
        found = await memory.recall(
            conn, signature="sig", category="format", subcategory="date_format"
        )
    assert found == []


async def test_vector_similarity_uses_same_model_only(db: Database) -> None:
    created = await make_tenant(db)
    async with db.tenant(created.tenant.id) as conn:
        await _remember(
            conn,
            "a",
            category="encoding",
            subcategory="invalid_bytes",
            embedding=[1.0, 0.0, 0.0],
            embedding_model="m1",
        )
        await _remember(
            conn,
            "b",
            category="encoding",
            subcategory="invalid_bytes",
            embedding=[0.0, 1.0],
            embedding_model="m2",
        )

        found = await memory.recall(
            conn,
            signature="zzz",
            category="values",
            subcategory="null",
            embedding=[0.9, 0.1, 0.0],
            embedding_model="m1",
        )
    assert [(r.memory.signature, r.match) for r in found] == [("a", "embedding")]
    assert 0.9 < found[0].score <= 1


async def test_vector_requires_model_name(db: Database) -> None:
    created = await make_tenant(db)
    async with db.tenant(created.tenant.id) as conn:
        with pytest.raises(ValueError):
            await _remember(conn, "x", embedding=[1.0])


async def test_memory_is_private_to_each_tenant(db: Database) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    async with db.tenant(a.tenant.id) as conn:
        await _remember(conn, "shared-signature")
    async with db.tenant(b.tenant.id) as conn:
        found = await memory.recall(
            conn, signature="shared-signature", category="format", subcategory="date_format"
        )
    assert found == []
