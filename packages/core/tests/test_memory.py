import os
from uuid import UUID

import pytest
from core_factories import make_tenant

from autorepair_core.agent import memory
from autorepair_core.db import Connection, Database
from autorepair_core.llm import profiles
from autorepair_core.llm.gateway import Embeddings, Gateway
from autorepair_core.llm.profiles import ProfileSettings
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor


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


async def test_dissimilar_vectors_are_not_recalled(db: Database) -> None:
    created = await make_tenant(db)
    async with db.tenant(created.tenant.id) as conn:
        await _remember(conn, "a", category="encoding", embedding=[1.0, 0.0], embedding_model="m1")
        found = await memory.recall(
            conn,
            signature="zzz",
            category="values",
            subcategory="null",
            embedding=[0.6, 0.8],  # similarité 0,6 : sous le seuil
            embedding_model="m1",
        )
    assert found == []


def test_embedding_text_follows_the_privacy_level() -> None:
    summary = memory.summarize(
        'invalid input syntax for type date: "31/12/2026"',
        "La date « 31/12/2026 » de jean@exemple.fr ne respecte pas le format.",
    )
    metadata = memory.embedding_text("metadata", "format", "date_format", summary)
    masked = memory.embedding_text("masked", "format", "date_format", summary)
    assert metadata.startswith("format/date_format : ") and "La date" not in metadata
    assert "La date" in masked and "jean@exemple.fr" not in masked


class KeywordEmbeddings:
    """Faux fournisseur : un axe par mot-clé, assez pour ordonner des pannes."""

    AXES = ("date", "encod", "null")

    def __init__(self, model: str = "e1") -> None:
        self.calls: list[list[str]] = []

    async def complete(self, *args: object) -> object:
        raise AssertionError("aucune complétion attendue")

    async def embed(self, profile: object, api_key: str | None, texts: list[str]) -> Embeddings:
        self.calls.append(texts)
        vectors = [[float(t.lower().count(k)) + 0.01 for k in self.AXES] for t in texts]
        return Embeddings(vectors=vectors, prompt_tokens=10 * len(texts), cost=0.0001)


async def embedding_gateway(
    db: Database, tenant_id: UUID, owner_id: UUID, client: object
) -> Gateway:
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    actor = Actor(type="user", id=owner_id)
    profile = await profiles.create_profile(
        db,
        store,
        tenant_id,
        actor,
        ProfileSettings(name="e", provider="openai", model="text-embedding-3-small"),
        "sk-test-0000",
    )
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.llm_profiles set enabled = true where id = %s", (profile.id,)
        )
    await profiles.assign(db, tenant_id, actor, "embeddings", [profile.id])
    return Gateway(db, store, client)  # type: ignore[arg-type]


async def test_memories_are_embedded_in_background_and_recalled_by_similarity(
    db: Database,
) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    client = KeywordEmbeddings()
    gateway = await embedding_gateway(db, tid, created.owner.id, client)
    async with db.tenant(tid) as conn:
        await memory.remember(
            conn, incident_id=None, signature="s1", category="encoding",
            subcategory="invalid_bytes", summary="UnicodeDecodeError — encodage du fichier",
            fix={"rule_id": "fix.declare_file_encoding"}, outcome="fixed",
        )  # fmt: skip
        await memory.remember(
            conn, incident_id=None, signature="s2", category="values", subcategory="null",
            summary="null value in column — valeurs nulles", fix=None, outcome="fixed",
        )  # fmt: skip

    assert tid in await memory.tenants_with_embeddings(db)
    assert await memory.embed_memories(db, gateway, tid) == {"vectorises": 2}
    # Rien de nouveau : pas d'appel au fournisseur.
    assert await memory.embed_memories(db, gateway, tid) == {"vectorises": 0}
    assert len(client.calls) == 1

    async with db.tenant(tid) as conn:
        cur = await conn.execute("select distinct embedding_model from app.incident_memories")
        assert [r["embedding_model"] for r in await cur.fetchall()] == [
            "openai/text-embedding-3-small"
        ]
        query = await gateway.embed(
            tid, lambda level: [memory.embedding_text(level, "schema", None, "encodage cassé")]
        )
        assert query is not None
        found = await memory.recall(
            conn, signature="autre", category="schema", subcategory=None,
            embedding=query.vectors[0], embedding_model=query.model,
        )  # fmt: skip
    assert [(r.memory.signature, r.match) for r in found] == [("s1", "embedding")]


async def test_changing_the_embedding_model_reindexes_memories(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    gateway = await embedding_gateway(db, tid, created.owner.id, KeywordEmbeddings())
    async with db.tenant(tid) as conn:
        await _remember(conn, "old", embedding=[1.0, 0.0, 0.0], embedding_model="ancien/modele")
    assert await memory.embed_memories(db, gateway, tid) == {"vectorises": 1}
    async with db.tenant(tid) as conn:
        cur = await conn.execute("select embedding_model from app.incident_memories")
        assert (await cur.fetchone()) == {"embedding_model": "openai/text-embedding-3-small"}
