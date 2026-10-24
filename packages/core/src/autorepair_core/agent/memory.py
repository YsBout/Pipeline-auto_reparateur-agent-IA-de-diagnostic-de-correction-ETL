"""Étape 3 — Chercher en mémoire : correctifs passés similaires (F-28).

Sans modèle d'embeddings, la recherche est déterministe : même signature, puis même
sous-catégorie, puis même catégorie. Avec un vecteur, la similarité cosinus s'y ajoute,
limitée aux souvenirs produits par le même modèle et au-delà d'un seuil.

Les vecteurs des souvenirs sont calculés en tâche de fond (`embed_memories`), jamais pendant
une décision : la clôture d'un incident ne dépend pas d'un appel au fournisseur. Un changement
de modèle déclenche la réindexation des souvenirs, au même rythme.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.detection.extract import normalize_message
from autorepair_core.llm.gateway import Gateway, embedding_model
from autorepair_core.llm.profiles import chain_for
from autorepair_core.privacy.masking import Masker, PrivacyLevel

Outcome = Literal["fixed", "rejected", "failed"]

# Scores des rapprochements déterministes.
SAME_SIGNATURE = 1.0
SAME_SUBCATEGORY = 0.6
SAME_CATEGORY = 0.3
# En deçà, deux pannes ne se ressemblent pas assez pour que l'une éclaire l'autre.
MIN_SIMILARITY = 0.8
# Un souvenir jugé bon par un humain passe devant un souvenir équivalent (F-30).
GOOD_FEEDBACK_BONUS = 0.05
EMBEDDING_BATCH = 50


class Memory(BaseModel):
    id: UUID
    incident_id: UUID | None
    signature: str
    category: str
    subcategory: str | None
    summary: str
    fix: dict[str, Any] | None
    outcome: Outcome
    feedback: Literal["good", "bad"] | None = None
    created_at: datetime


class Recollection(BaseModel):
    memory: Memory
    score: float
    match: Literal["signature", "subcategory", "category", "embedding"]


def summarize(error_message: str, cause: str | None) -> str:
    """Résumé nettoyé d'un incident : erreur sans ses valeurs variables, et cause."""
    return f"{normalize_message(error_message)[:500]} — {cause or ''}".strip(" —")


def embedding_text(
    level: PrivacyLevel, category: str, subcategory: str | None, summary: str
) -> str:
    """Texte vectorisé, au niveau d'envoi du profil (F-12). Le même pour un souvenir et pour
    l'incident qu'on lui compare : leurs vecteurs restent comparables."""
    head = f"{category}/{subcategory or '-'}"
    if level == "metadata":
        # Erreur normalisée seule : la cause peut citer une valeur du client.
        return f"{head} : {summary.split(' — ')[0]}"
    masker = Masker()
    return f"{head} : {masker.secrets(summary) if level == 'raw' else masker.text(summary)}"


def _vector(values: list[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


async def remember(
    conn: Connection,
    *,
    incident_id: UUID | None,
    signature: str,
    category: str,
    subcategory: str | None,
    summary: str,
    fix: dict[str, Any] | None,
    outcome: Outcome,
    embedding: list[float] | None = None,
    embedding_model: str | None = None,
) -> UUID:
    if (embedding is None) != (embedding_model is None):
        raise ValueError("un vecteur s'enregistre toujours avec le nom de son modèle")
    cur = await conn.execute(
        """
        insert into app.incident_memories
          (tenant_id, incident_id, signature, category, subcategory, summary, fix, outcome,
           embedding, embedding_model)
        values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s,
                %s::extensions.vector, %s)
        returning id
        """,
        (
            incident_id,
            signature,
            category,
            subcategory,
            summary,
            None if fix is None else Jsonb(fix),
            outcome,
            None if embedding is None else _vector(embedding),
            embedding_model,
        ),
    )
    memory_id: UUID = (await fetch_one(cur))["id"]
    return memory_id


async def recall(
    conn: Connection,
    *,
    signature: str,
    category: str,
    subcategory: str | None,
    embedding: list[float] | None = None,
    embedding_model: str | None = None,
    limit: int = 5,
) -> list[Recollection]:
    """Correctifs réussis et non désavoués, du plus au moins semblable."""
    use_vector = embedding is not None and embedding_model is not None
    cur = await conn.execute(
        """
        with scored as (
          select m.*,
                 case
                   when m.signature = %(signature)s then %(same_signature)s
                   when m.category = %(category)s
                        and m.subcategory is not distinct from %(subcategory)s
                     then %(same_subcategory)s
                   when m.category = %(category)s then %(same_category)s
                   else 0
                 end as rule_score,
                 case
                   when %(use_vector)s and m.embedding_model = %(model)s
                     then 1 - (m.embedding operator(extensions.<=>) %(vector)s::extensions.vector)
                 end as vector_score
          from app.incident_memories m
          where m.outcome = 'fixed' and m.feedback is distinct from 'bad'
        )
        select id, incident_id, signature, category, subcategory, summary, fix, outcome,
               feedback, created_at, rule_score, vector_score
        from scored
        where rule_score > 0 or vector_score >= %(min_similarity)s
        order by greatest(rule_score, coalesce(vector_score, 0))
                   + case when feedback = 'good' then %(bonus)s else 0 end desc,
                 created_at desc
        limit %(limit)s
        """,
        {
            "signature": signature,
            "category": category,
            "subcategory": subcategory,
            "same_signature": SAME_SIGNATURE,
            "same_subcategory": SAME_SUBCATEGORY,
            "same_category": SAME_CATEGORY,
            "use_vector": use_vector,
            "model": embedding_model,
            "vector": _vector(embedding) if embedding is not None else None,
            "min_similarity": MIN_SIMILARITY,
            "bonus": GOOD_FEEDBACK_BONUS,
            "limit": limit,
        },
    )
    results = []
    for row in await cur.fetchall():
        rule_score = float(row.pop("rule_score"))
        vector_score = row.pop("vector_score")
        if (
            vector_score is not None
            and float(vector_score) >= MIN_SIMILARITY
            and float(vector_score) > rule_score
        ):
            score, match = float(vector_score), "embedding"
        else:
            score = rule_score
            match = (
                "signature"
                if rule_score == SAME_SIGNATURE
                else "subcategory"
                if rule_score == SAME_SUBCATEGORY
                else "category"
            )
        if row["feedback"] == "good":
            score = min(1.0, score + GOOD_FEEDBACK_BONUS)
        results.append(
            Recollection(memory=Memory.model_validate(row), score=round(score, 4), match=match)
        )
    return results


async def embed_memories(db: Database, gateway: Gateway, tenant_id: UUID) -> dict[str, int]:
    """Calcule les vecteurs manquants, ou produits par un modèle qui n'est plus dans la chaîne
    du tenant (réindexation). Un lot par passage ; la tâche planifiée reprend la suite."""
    async with db.tenant(tenant_id) as conn:
        chain = await chain_for(conn, "embeddings")
        if not chain:
            return {"vectorises": 0}
        cur = await conn.execute(
            """
            select id, category, subcategory, summary from app.incident_memories
            where embedding_model is null or embedding_model <> all(%s)
            order by created_at desc
            limit %s
            """,
            ([embedding_model(p) for p in chain], EMBEDDING_BATCH),
        )
        rows = await cur.fetchall()
    if not rows:
        return {"vectorises": 0}
    result = await gateway.embed(
        tenant_id,
        lambda level: [
            embedding_text(level, r["category"], r["subcategory"], r["summary"]) for r in rows
        ],
    )
    if result is None:
        return {"vectorises": 0}
    async with db.tenant(tenant_id) as conn:
        for row, vector in zip(rows, result.vectors, strict=True):
            await conn.execute(
                "update app.incident_memories set embedding = %s::extensions.vector, "
                "embedding_model = %s where id = %s",
                (_vector(vector), result.model, row["id"]),
            )
    return {"vectorises": len(rows)}


async def tenants_with_embeddings(db: Database, limit: int = 500) -> list[UUID]:
    async with db.anonymous() as conn:
        cur = await conn.execute("select tenant_id from app.tenants_with_embeddings(%s)", (limit,))
        return [row["tenant_id"] for row in await cur.fetchall()]
