"""Copie WORM du journal d'audit (F-33)."""

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
import pytest
from core_factories import make_tenant

from autorepair_core.db import Database
from autorepair_core.tenancy import archive, audit
from autorepair_core.tenancy.archive import ArchiveError, LocalArchive, S3ObjectLockArchive
from autorepair_core.tenancy.models import Actor

EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_sigv4_matches_the_aws_reference_example() -> None:
    # Exemple « GET Object » de la documentation AWS Signature V4 pour S3.
    authorization = archive.sigv4_authorization(
        method="GET",
        host="examplebucket.s3.amazonaws.com",
        path="/test.txt",
        headers={
            "range": "bytes=0-9",
            "x-amz-content-sha256": EMPTY_SHA256,
            "x-amz-date": "20130524T000000Z",
        },
        payload_sha256=EMPTY_SHA256,
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        when=datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert authorization == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


async def test_s3_put_uses_object_lock_and_never_overwrites() -> None:
    seen: list[httpx.Request] = []
    stored: dict[str, bytes] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=stored[request.url.path])
        if request.url.path in stored:
            return httpx.Response(412)
        stored[request.url.path] = request.content
        return httpx.Response(200)

    store = S3ObjectLockArchive(
        endpoint="https://s3.fr-par.scw.cloud",
        bucket="journal",
        region="fr-par",
        access_key="AK",
        secret_key="SK",
        transport=httpx.MockTransport(handle),
    )
    until = datetime(2031, 10, 24, tzinfo=UTC)
    key = "tenants/t/audit/000000000001-000000000002.ndjson"
    await store.put(key, b"{}\n", until)

    [request] = seen
    assert request.method == "PUT"
    assert request.url.path == f"/journal/{key}"
    assert request.headers["x-amz-object-lock-mode"] == "COMPLIANCE"
    assert request.headers["x-amz-object-lock-retain-until-date"] == "2031-10-24T00:00:00Z"
    assert request.headers["if-none-match"] == "*"
    assert request.headers["content-md5"]
    assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AK/")
    # Reprise après une panne : le même contenu est accepté, sans réécriture.
    await store.put(key, b"{}\n", until)
    assert [r.method for r in seen] == ["PUT", "PUT", "GET"]
    assert seen[2].headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AK/")
    with pytest.raises(ArchiveError, match="déjà présent"):
        await store.put(key, b"falsifie\n", until)


async def test_batch_deposited_but_not_recorded_is_resumed(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    store = LocalArchive(tmp_path)

    # Panne juste après le dépôt : l'objet existe, le registre ne le connaît pas.
    class Crash(Exception):
        pass

    real_put = store.put

    async def put_then_crash(key: str, data: bytes, retain_until: datetime) -> None:
        await real_put(key, data, retain_until)
        raise Crash

    monkeypatch.setattr(store, "put", put_then_crash)
    with pytest.raises(Crash):
        await archive.archive_tenant(db, store, tid)
    monkeypatch.undo()

    batch = await archive.archive_tenant(db, store, tid)
    assert batch is not None and batch.from_seq == 1
    assert [b.from_seq for b in await archive.list_archives(db, tid, created.owner.id)] == [1]


async def test_journal_is_copied_in_chained_batches(db: Database, tmp_path: Path) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = LocalArchive(tmp_path)

    first = await archive.archive_tenant(db, store, tid)
    assert first is not None and first.from_seq == 1
    assert await archive.archive_tenant(db, store, tid) is None  # rien de nouveau
    async with db.tenant(tid, created.owner.id) as conn:
        await audit.record(conn, actor, "pipeline.updated", "pipeline", None)
    second = await archive.archive_tenant(db, store, tid)
    assert second is not None and second.from_seq == first.to_seq + 1

    path = tmp_path / second.object_key
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    previous = (tmp_path / first.object_key).read_text().splitlines()[-1]
    # Le lot suivant reprend la chaîne sur la dernière empreinte copiée.
    assert lines[0]["prev_hash"] == json.loads(previous)["hash"]
    assert not path.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    with pytest.raises(ArchiveError):
        await store.put(second.object_key, b"falsifie", second.retain_until)
    listed = await archive.list_archives(db, tid, created.owner.id)
    assert [b.from_seq for b in listed] == [second.from_seq, first.from_seq]


async def test_tampered_journal_is_not_copied(db: Database, admin_url: str, tmp_path: Path) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = LocalArchive(tmp_path)
    await archive.archive_tenant(db, store, tid)
    async with db.tenant(tid, created.owner.id) as conn:
        await audit.record(conn, actor, "pipeline.updated", "pipeline", None)
        await audit.record(conn, actor, "pipeline.updated", "pipeline", None)
    # Altération directe en base, déclencheur d'immuabilité contourné par un superutilisateur.
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute("alter table app.audit_events disable trigger audit_events_immutable")
        try:
            admin.execute(
                "update app.audit_events set prev_hash = '\\x00' "
                "where tenant_id = %s and seq = (select max(seq) from app.audit_events "
                "where tenant_id = %s)",
                (tid, tid),
            )
        finally:
            admin.execute("alter table app.audit_events enable trigger audit_events_immutable")

    with pytest.raises(ArchiveError, match="chaîne rompue"):
        await archive.archive_tenant(db, store, tid)


async def test_scheduled_copy_covers_every_tenant(db: Database, tmp_path: Path) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    result = await archive.archive_all(db, LocalArchive(tmp_path))
    # La base de test est partagée : un tenant falsifié par un autre test compte en échec,
    # sans empêcher la copie des autres.
    assert result["lots"] >= 2
    for created in (a, b):
        assert await archive.list_archives(db, created.tenant.id, created.owner.id)
    assert os.listdir(tmp_path / "tenants")


async def test_erasing_a_tenant_keeps_its_archive_register(
    db: Database, admin_url: str, tmp_path: Path
) -> None:
    from autorepair_core import administration

    created = await make_tenant(db)
    tid = created.tenant.id
    await archive.archive_tenant(db, LocalArchive(tmp_path), tid)
    await administration.request_deletion(
        db, tid, Actor(type="user", id=created.owner.id), created.tenant.slug
    )
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(
            "update app.tenants set deletion_scheduled_for = now() - interval '1 minute' "
            "where id = %s",
            (tid,),
        )
    assert tid in await administration.erase_due_tenants(db)
    with psycopg.connect(admin_url) as admin:
        row = admin.execute(
            "select count(*) from app.audit_archives where tenant_id = %s", (tid,)
        ).fetchone()
    assert row is not None and row[0] == 1
