"""Modification des intégrations : connecteurs, profils LLM et canaux de notification."""

import os

import pytest
from core_factories import make_tenant

from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database
from autorepair_core.llm import profiles
from autorepair_core.llm.profiles import ProfileSettings
from autorepair_core.notifications import service as notifications
from autorepair_core.notifications.service import ChannelCreate, ChannelUpdate
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

SOURCE = {"host": "db.exemple.fr", "database": "shop", "user": "lecteur"}
SLACK = "https://hooks.slack.com/services/T000/B000/ancien"


async def test_a_connector_is_edited_and_keeps_its_secret(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    source = await connectors.create_connector(
        db, store, tid, actor, kind="postgres", name="entrepot", config=SOURCE, secret="mdp-1"
    )

    edited = await connectors.update_connector(
        db, store, tid, actor, source.id,
        name="entrepot-prod", config={**SOURCE, "port": 6432}, secret=None,
    )  # fmt: skip
    assert (edited.name, edited.config["port"], edited.has_secret) == ("entrepot-prod", 6432, True)
    assert edited.health == "unknown"
    assert await store.get(tid, connectors.secret_name(source.id)) == "mdp-1"

    await connectors.update_connector(
        db, store, tid, actor, source.id, name="entrepot-prod", config=SOURCE, secret="mdp-2"
    )
    assert await store.get(tid, connectors.secret_name(source.id)) == "mdp-2"
    event = (await audit.list_events(db, tid, created.owner.id))[-1]
    assert event.action == "connector.updated" and "mdp-2" not in str(event.data)

    with pytest.raises(ValueError):
        await connectors.update_connector(
            db, store, tid, actor, source.id, name="x", config={"host": "a b"}, secret=None
        )


async def test_changing_the_model_requires_a_new_verification(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    settings = ProfileSettings(name="m", provider="openai", model="gpt-4o-mini")
    profile = await profiles.create_profile(db, store, tid, actor, settings, "sk-test-0000")
    async with db.tenant(tid) as conn:
        await conn.execute(
            "update app.llm_profiles set enabled = true, verified_at = now() where id = %s",
            (profile.id,),
        )

    # Un budget ou un délai ne change pas le modèle : le profil reste actif.
    budget = settings.model_copy(update={"monthly_token_budget": 50_000, "name": "principal"})
    kept = await profiles.update_profile(db, store, tid, actor, profile.id, budget, None)
    assert (kept.name, kept.monthly_token_budget, kept.enabled) == ("principal", 50_000, True)

    other = budget.model_copy(update={"model": "gpt-4o"})
    changed = await profiles.update_profile(db, store, tid, actor, profile.id, other, None)
    assert (changed.model, changed.enabled, changed.verified_at) == ("gpt-4o", False, None)
    assert await store.get(tid, profiles.secret_name(profile.id)) == "sk-test-0000"

    with pytest.raises(profiles.ProfileError, match="brut"):
        raw = other.model_copy(update={"privacy_level": "raw"})
        await profiles.update_profile(db, store, tid, actor, profile.id, raw, None)


async def test_a_channel_is_edited_and_keeps_its_slack_url(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    slack = await notifications.create_channel(
        db, store, tid, actor, ChannelCreate(kind="slack", name="data", slack_webhook_url=SLACK)
    )
    edited = await notifications.update_channel(
        db, store, tid, actor, slack.id,
        ChannelUpdate(name="data-astreinte", min_severity="critical", enabled=False),
    )  # fmt: skip
    assert (edited.name, edited.min_severity) == ("data-astreinte", "critical")
    assert edited.enabled is False
    assert await store.get(tid, f"notification.{slack.id}") == SLACK

    mail = await notifications.create_channel(
        db, store, tid, actor, ChannelCreate(kind="email", name="m", recipients=["a@exemple.fr"])
    )
    with pytest.raises(notifications.ChannelError, match="destinataire"):
        await notifications.update_channel(db, store, tid, actor, mail.id, ChannelUpdate(name="m"))
    edited = await notifications.update_channel(
        db, store, tid, actor, mail.id, ChannelUpdate(name="m", recipients=["b@exemple.fr"])
    )
    assert edited.recipients == ["b@exemple.fr"]
