"""Exécution du banc : chaque panne traverse les vraies étapes de l'agent (extraction,
qualification, catalogue, sandbox), puis la sortie corrigée est comparée à l'attendue."""

import json
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from functools import partial
from typing import Any, Literal

from autorepair_bench.scenarios import Scenario, all_scenarios
from autorepair_core.agent.qualify import qualify
from autorepair_core.detection.extract import extract
from autorepair_core.fixes import catalogue
from autorepair_core.fixes.models import FixContext, context_from_samples
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.sandbox import runner_script
from autorepair_core.sandbox.job import UnsupportedJobError, assertions_for, build_job

Outcome = Literal["repaired", "false_correction", "rejected_by_sandbox", "escalated"]


@dataclass
class Result:
    id: str
    category: str
    level: int
    secret: bool
    diagnosis_correct: bool
    diagnosis: str
    outcome: Outcome
    rule_id: str | None
    detail: str


def _value(v: Any) -> str:
    """Comparaison par valeur : 123.450 (décimal) et 123.45 (flottant) sont égaux."""
    if isinstance(v, bool) or v is None:
        return str(v)
    if isinstance(v, int | float | Decimal):
        return repr(round(float(v), 6))
    return str(v)


def _canonical(rows: list[Any]) -> Counter[str]:
    return Counter(json.dumps([_value(v) for v in row]) for row in rows)


def fix_context(scenario: Scenario) -> FixContext:
    """Contexte donné à l'agent, construit comme en production depuis l'échantillon."""
    return context_from_samples(scenario.tables, files=scenario.raw_files)


def run_scenario(scenario: Scenario) -> Result:
    error = extract(logs=scenario.logs)
    q = qualify(
        error_type=error.error_type,
        message=error.message,
        traceback=error.traceback,
        logs=scenario.logs,
        dataset=error.dataset,
    )
    diagnosis = f"{q.category}/{q.subcategory}"
    result = partial(
        Result,
        id=scenario.id,
        category=scenario.category,
        level=scenario.level,
        secret=scenario.secret,
        diagnosis_correct=(q.category, q.subcategory) == scenario.expected,
        diagnosis=diagnosis,
    )
    problem = catalogue.Problem(q.category, q.subcategory, q.evidence, q.confidence)
    workspace = Workspace(scenario.files)
    proposal = catalogue.propose(problem, workspace, fix_context(scenario))
    if proposal is None:
        return result(outcome="escalated", rule_id=None, detail="aucun correctif du catalogue")

    changes = [{"path": c.path, "before": c.before, "after": c.after} for c in proposal.changes]
    try:
        job = build_job(
            form=proposal.form,
            changes=changes,
            parameters=proposal.parameters,
            tables=scenario.tables,
            assertions=assertions_for(q.category, q.subcategory, q.evidence, proposal.parameters),
            files=scenario.raw_files,
        )
    except UnsupportedJobError as exc:
        return result(outcome="escalated", rule_id=proposal.rule_id, detail=f"non testable : {exc}")

    report = runner_script.run_job(job)
    if not report["passed"]:
        failed = [c["name"] for c in report["checks"] if c["passed"] is False]
        return result(
            outcome="rejected_by_sandbox",
            rule_id=proposal.rule_id,
            detail=f"contrôles en échec : {failed}",
        )

    if job.get("kind") == "decode":
        decoded = runner_script.decoded_files(job, job["encoding"])
        produced: dict[str, Any] = {
            "ok": all(r["ok"] for r in decoded.values()),
            "rows": [row for r in decoded.values() if r["ok"] for row in r["rows"]],
        }
    else:
        target = next(m for m in job["models"] if m["role"] == "target")
        produced = runner_script._run(job["tables"], target["after"])
    if (
        scenario.expected_rows is not None
        and produced["ok"]
        and _canonical(produced["rows"]) == _canonical(scenario.expected_rows)
    ):
        return result(
            outcome="repaired",
            rule_id=proposal.rule_id,
            detail="sortie conforme à l'attendu",
        )
    return result(
        outcome="false_correction",
        rule_id=proposal.rule_id,
        detail="tests passés mais sortie fausse",
    )


def _rate(results: list[Result], outcome: Outcome) -> float:
    return round(sum(r.outcome == outcome for r in results) / len(results), 4) if results else 0.0


def summarize(results: list[Result]) -> dict[str, Any]:
    def block(subset: list[Result]) -> dict[str, Any]:
        return {
            "count": len(subset),
            "repair_rate": _rate(subset, "repaired"),
            "diagnosis_accuracy": round(sum(r.diagnosis_correct for r in subset) / len(subset), 4)
            if subset
            else 0.0,
            "false_correction_rate": _rate(subset, "false_correction"),
            "rejected_by_sandbox_rate": _rate(subset, "rejected_by_sandbox"),
            "escalation_rate": _rate(subset, "escalated"),
        }

    return {
        "overall": block(results),
        "secret_subset": block([r for r in results if r.secret]),
        "by_category": {
            c: block([r for r in results if r.category == c])
            for c in dict.fromkeys(r.category for r in results)
        },
        "by_level": {str(lv): block([r for r in results if r.level == lv]) for lv in (1, 2, 3)},
        "origins": dict(
            Counter(
                "catalogue" if r.rule_id else "aucun" for r in results if r.outcome != "escalated"
            )
        ),
        "results": [asdict(r) for r in results],
    }


def run(seed: int = 2026) -> dict[str, Any]:
    return summarize([run_scenario(s) for s in all_scenarios(seed)])


# Barrières de qualité (chapitre 12) ------------------------------------------------------

TARGETS = {"repair_rate": 0.70, "diagnosis_accuracy": 0.90, "false_correction_rate": 0.02}
MAX_REPAIR_DROP = 0.02


def gate(summary: dict[str, Any], baseline: dict[str, Any] | None) -> list[str]:
    """Raisons de bloquer la version : fausses corrections au-dessus de 2 %, ou taux de
    réparation en baisse de plus de deux points par rapport à la référence."""
    overall = summary["overall"]
    problems = []
    if overall["false_correction_rate"] > TARGETS["false_correction_rate"]:
        problems.append(f"fausses corrections {overall['false_correction_rate']:.1%} > 2 %")
    if baseline is not None:
        drop = baseline["overall"]["repair_rate"] - overall["repair_rate"]
        if drop > MAX_REPAIR_DROP:
            problems.append(
                f"taux de réparation en baisse de {drop:.1%} par rapport à la référence"
            )
        lost = baseline["overall"]["diagnosis_accuracy"] - overall["diagnosis_accuracy"]
        if lost > MAX_REPAIR_DROP:
            problems.append(f"diagnostic correct en baisse de {lost:.1%}")
    return problems
