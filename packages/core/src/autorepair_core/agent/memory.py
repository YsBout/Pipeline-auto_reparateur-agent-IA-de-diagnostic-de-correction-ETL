"""Étape 3 — Chercher en mémoire : correctifs passés similaires (F-28).

Sans modèle d'embeddings, la recherche est déterministe : même signature, puis même
sous-catégorie, puis même catégorie. Avec un vecteur, la similarité cosinus s'y ajoute,
limitée aux souvenirs produits par le même modèle.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.db import Connection, fetch_one

Outcome = Literal["fixed", "rejected", "failed"]

# Scores des rapprochements déterministes.
SAME_SIGNATURE = 1.0
SAME_SUBCATEGORY = 0.6
SAME_CATEGORY = 0.3


class Memory(BaseModel):
    id: UUID
    incident_id: UUID | None
    signature: str
    category: str
    subcategory: str | None
    summary: str
    fix: dict[str, Any] | None
    outcome: Outcome
    created_at: datetime


class Recollection(BaseModel):
    memory: Memory
    score: float
    match: Literal["signature", "subcategory", "category", "embedding"]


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
               created_at, rule_score, vector_score
        from scored
        where rule_score > 0 or vector_score is not null
        order by greatest(rule_score, coalesce(vector_score, 0)) desc, created_at desc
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
            "limit": limit,
        },
    )
    results = []
    for row in await cur.fetchall():
        rule_score = float(row.pop("rule_score"))
        vector_score = row.pop("vector_score")
        if vector_score is not None and float(vector_score) > rule_score:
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
        results.append(
            Recollection(memory=Memory.model_validate(row), score=round(score, 4), match=match)
        )
    return results
