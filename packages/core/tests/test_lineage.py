"""Rayon d'impact en aval lu dans le projet dbt (F-17)."""

from autorepair_core.agent.submit import assess_risk
from autorepair_core.fixes import lineage
from autorepair_core.fixes.workspace import Workspace

FILES = {
    "dbt_project.yml": "name: shop\n",
    "models/staging/stg_orders.sql": "select * from {{ source('raw', 'orders') }}",
    "models/marts/fct_orders.sql": "select * from {{ ref('stg_orders') }}",
    "models/marts/fct_revenue.sql": "select sum(amount) from {{ ref('shop', 'fct_orders') }}",
    "models/marts/dim_customers.sql": "select * from {{ ref('stg_customers') }}",
    "models/reporting/rpt_daily.sql": 'select * from {{ ref("fct_revenue", v=2) }}',
    "models/exposures.yml": """
version: 2
exposures:
  - name: tableau_de_bord_ventes
    type: dashboard
    url: https://bi.exemple.fr/ventes
    owner: {name: Équipe finance, email: finance@exemple.fr}
    depends_on:
      - ref('rpt_daily')
  - name: application_crm
    type: application
    depends_on: ["ref('dim_customers')"]
""",
    "models/broken.yml": "exposures: [: :",
}


def test_downstream_models_and_exposures() -> None:
    impact = lineage.downstream(Workspace(FILES), ["models/marts/fct_orders.sql"])
    assert impact is not None
    assert impact.changed_models == ["fct_orders"]
    assert impact.downstream_models == ["fct_revenue", "rpt_daily"]
    [exposure] = impact.exposures
    assert (exposure.name, exposure.type, exposure.owner) == (
        "tableau_de_bord_ventes",
        "dashboard",
        "Équipe finance",
    )


def test_no_impact_outside_dbt_or_for_new_files() -> None:
    assert lineage.downstream(Workspace({"etl/load.py": "x"}), ["etl/load.py"]) is None
    assert lineage.downstream(Workspace(FILES), ["models/marts/nouveau__quarantine.sql"]) is None
    leaf = lineage.downstream(Workspace(FILES), ["models/reporting/rpt_daily.sql"])
    assert leaf is not None and leaf.downstream_models == [] and len(leaf.exposures) == 1


CHECKS = [{"name": "corrected_model_runs", "passed": True, "detail": ""}]
CHANGES = [{"path": "models/marts/fct_orders.sql", "before": "a", "after": "b"}]


def test_impact_raises_the_risk_level() -> None:
    base = {
        "diagnosis_confidence": 0.95,
        "fix_confidence": 0.9,
        "checks": CHECKS,
        "changes": CHANGES,
    }
    assert assess_risk(**base).level == "low"  # type: ignore[arg-type]
    one = {"downstream_models": ["fct_revenue"], "exposures": [{"name": "ventes"}]}
    risk = assess_risk(**base, impact=one)  # type: ignore[arg-type]
    assert risk.level == "medium" and risk.exposures == [{"name": "ventes"}]
    assert any("tableau(x) de bord" in r for r in risk.reasons)
    wide = {"downstream_models": [f"m{i}" for i in range(10)], "exposures": []}
    assert assess_risk(**base, impact=wide).level == "high"  # type: ignore[arg-type]
    rows = {"before": {"ok": True, "row_count": 10}, "after": {"ok": True, "row_count": 8}}
    risk = assess_risk(**base, outputs=rows)  # type: ignore[arg-type]
    assert risk.sample_rows == {"before": 10, "after": 8}
    assert any("2 ligne(s)" in r for r in risk.reasons)
