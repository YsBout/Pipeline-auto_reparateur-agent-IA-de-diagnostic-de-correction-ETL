from collections import Counter

from autorepair_bench.run import gate, run_scenario, summarize
from autorepair_bench.scenarios import CATEGORIES, all_scenarios


def test_bench_has_120_faults_in_six_categories_and_three_levels() -> None:
    scenarios = all_scenarios()
    assert len(scenarios) == 120
    assert Counter(s.category for s in scenarios) == dict.fromkeys(CATEGORIES, 20)
    assert Counter(s.level for s in scenarios) == {1: 42, 2: 42, 3: 36}
    assert 0.1 < sum(s.secret for s in scenarios) / 120 < 0.3
    assert [s.logs for s in all_scenarios()] == [s.logs for s in scenarios]


def test_scenarios_go_through_the_real_agent() -> None:
    by_id = {s.id: s for s in all_scenarios()}
    assert run_scenario(by_id["schema-00"]).outcome == "repaired"
    # Dates américaines toutes ambiguës : l'agent doit s'abstenir, pas deviner.
    assert run_scenario(by_id["date-14"]).outcome == "escalated"
    # Même clé, montants différents : DISTINCT ne suffit pas, la sandbox doit l'arrêter.
    assert run_scenario(by_id["duplicates-14"]).outcome == "rejected_by_sandbox"
    # Fichier Windows-1252 : correctif d'encodage prouvé par décodage en sandbox.
    assert run_scenario(by_id["encoding-00"]).outcome == "repaired"
    # Fichier mélangé UTF-8 et Windows-1252 : aucune lecture unique, l'agent s'abstient.
    assert run_scenario(by_id["encoding-14"]).outcome == "escalated"


def test_gate() -> None:
    def summary(repair: float, false: float, diagnosis: float = 1.0) -> dict[str, object]:
        return {
            "overall": {
                "repair_rate": repair,
                "false_correction_rate": false,
                "diagnosis_accuracy": diagnosis,
            }
        }

    assert gate(summary(0.6, 0.0), summary(0.6, 0.0)) == []  # type: ignore[arg-type]
    assert gate(summary(0.6, 0.03), None) == ["fausses corrections 3.0% > 2 %"]  # type: ignore[arg-type]
    assert gate(summary(0.57, 0.0), summary(0.6, 0.0)) == [  # type: ignore[arg-type]
        "taux de réparation en baisse de 3.0% par rapport à la référence"
    ]


def test_summary_rates() -> None:
    results = [run_scenario(s) for s in all_scenarios() if s.id in {"schema-00", "encoding-14"}]
    overall = summarize(results)["overall"]
    assert overall["count"] == 2 and overall["repair_rate"] == 0.5
