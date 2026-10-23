"""`uv run autorepair-bench [--baseline fichier] [--output fichier]`"""

import argparse
import json
import sys
from pathlib import Path

from autorepair_bench.run import TARGETS, gate, run

_LABELS = {
    "repair_rate": "Réparations réussies",
    "diagnosis_accuracy": "Diagnostic correct",
    "false_correction_rate": "Fausses corrections",
    "rejected_by_sandbox_rate": "Arrêtées par la sandbox",
    "escalation_rate": "Escaladées",
}


def _line(name: str, block: dict[str, float]) -> str:
    cells = "  ".join(f"{block[k]:>7.1%}" for k in _LABELS)
    return f"{name:<16}{block['count']:>5}  {cells}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Banc d'injection de pannes")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--baseline", type=Path, help="résultats de référence (JSON)")
    parser.add_argument("--output", type=Path, help="écrire les résultats complets (JSON)")
    args = parser.parse_args()

    summary = run(args.seed)
    header = "  ".join(f"{label[:7]:>7}" for label in _LABELS.values())
    print(f"{'':<16}{'n':>5}  {header}")
    print(_line("Ensemble", summary["overall"]))
    print(_line("Sous-ens. secret", summary["secret_subset"]))
    for name, block in summary["by_category"].items():
        print(_line(name, block))
    for level, block in summary["by_level"].items():
        print(_line(f"niveau {level}", block))
    print(
        "Cibles :",
        ", ".join(
            f"{_LABELS[k]} {'≤' if 'false' in k else '≥'} {v:.0%}" for k, v in TARGETS.items()
        ),
    )

    if args.output:
        args.output.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    problems = gate(summary, baseline)
    for problem in problems:
        print(f"BARRIÈRE : {problem}", file=sys.stderr)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
