from uuid import UUID

import pytest

from autorepair_worker import fanout

A, B, C = UUID(int=1), UUID(int=2), UUID(int=3)


class ExpectedError(Exception):
    pass


async def test_one_failing_tenant_does_not_stop_the_others(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported: list[tuple[str, UUID | None, str | None]] = []
    monkeypatch.setattr(
        fanout.observability,
        "report",
        lambda exc, tenant_id=None, job=None: reported.append((str(exc), tenant_id, job)),
    )

    async def work(tenant_id: UUID) -> dict[str, int]:
        if tenant_id == B:
            raise RuntimeError("canal mal configuré")
        return {"sent": 2, "failed": 1}

    outcome = await fanout.for_each_tenant("dispatch-notifications", [A, B, C], work)

    assert outcome.failed == 1
    assert fanout.add_up(outcome.results, ("sent", "failed")) == {"sent": 4, "failed": 2}
    assert reported == [("canal mal configuré", B, "dispatch-notifications")]
    assert str(B) in caplog.text


async def test_expected_errors_are_counted_without_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reported: list[object] = []
    monkeypatch.setattr(fanout.observability, "report", lambda *a, **k: reported.append(a))

    async def work(target: tuple[UUID, int]) -> int:
        if target[1] == 0:
            raise ExpectedError
        return target[1]

    outcome = await fanout.for_each(
        "poll", [(A, 1), (B, 0), (C, 3)], work, lambda t: t[0], expected=(ExpectedError,)
    )

    assert (outcome.results, outcome.failed, reported) == ([1, 3], 1, [])


def test_add_up_treats_missing_counters_as_zero() -> None:
    assert fanout.add_up([{"sent": 1}, {}], ("sent", "failed")) == {"sent": 1, "failed": 0}
