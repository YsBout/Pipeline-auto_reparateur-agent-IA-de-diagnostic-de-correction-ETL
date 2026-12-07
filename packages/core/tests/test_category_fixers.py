"""Correcteurs par catégorie (docs/SYSTEME_MULTI_AGENT.md, étape 3).

Désactivés : consignes du correcteur général, inchangées. Activés : la méthode du spécialiste de
la catégorie s'ajoute aux consignes ; une catégorie sans spécialiste garde le correcteur
général."""

from typing import Any

from test_assist import FILTERED, OUTLIER_LOGS, REPO, SAMPLES, ScriptedLLM, incident, llm_tenant

from autorepair_core import administration
from autorepair_core.administration import Policy
from autorepair_core.agent import diagnosis, repair
from autorepair_core.agent.assist import FIX_INSTRUCTIONS
from autorepair_core.agent.category_fixers import CATEGORY_FIXERS, category_fixer
from autorepair_core.agent.qualify import Category
from autorepair_core.db import Database
from autorepair_core.llm.gateway import Completion
from autorepair_core.llm.profiles import Profile
from autorepair_core.tenancy.models import Actor


class RecordingLLM(ScriptedLLM):
    """Garde aussi les consignes (message système) de chaque appel."""

    def __init__(self, *answers: dict[str, Any] | str) -> None:
        super().__init__(*answers)
        self.instructions: list[str] = []

    async def complete(
        self,
        profile: Profile,
        api_key: str | None,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
    ) -> Completion:
        self.instructions.append(messages[0]["content"])
        return await super().complete(profile, api_key, messages, schema)


FIX = {
    "summary": "Écarter les montants hors limites.",
    "confidence": 0.9,
    "files": [{"path": "models/marts/fct_orders.sql", "content": FILTERED}],
    "notes": [],
}


def test_every_known_category_has_a_fixer_and_unknown_keeps_the_general_one() -> None:
    known = {c.value for c in Category} - {Category.UNKNOWN.value}
    assert set(CATEGORY_FIXERS) == known
    on = Policy(specialist_agents=["category_fixers"])
    assert category_fixer(on, "values") is CATEGORY_FIXERS["values"]
    assert category_fixer(on, Category.UNKNOWN.value) is None
    assert category_fixer(Policy(), "values") is None


async def run(db: Database, *, enabled: bool) -> tuple[RecordingLLM, Any]:
    client = RecordingLLM(FIX)
    created, gateway = await llm_tenant(db, client)
    if enabled:
        await administration.update_policy(
            db,
            created.tenant.id,
            Actor(type="user", id=created.owner.id),
            Policy(specialist_agents=["category_fixers"]),
        )
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)
    assert fixed.outcome == "proposed" and fixed.fix is not None
    return client, fixed.fix


async def test_disabled_fixers_keep_the_general_instructions(db: Database) -> None:
    client, fix = await run(db, enabled=False)

    [instructions] = client.instructions
    assert FIX_INSTRUCTIONS in instructions and "correcteur spécialisé" not in instructions
    assert "specialist" not in fix.parameters
    assert not any("Correcteur spécialisé" in note for note in fix.notes)


async def test_enabled_fixer_adds_the_method_of_its_category(db: Database) -> None:
    client, fix = await run(db, enabled=True)

    [instructions] = client.instructions
    values = CATEGORY_FIXERS["values"]
    assert FIX_INSTRUCTIONS in instructions and values.method in instructions
    assert fix.parameters["specialist"] == "values"
    assert f"Correcteur spécialisé : {values.label}." in fix.notes
