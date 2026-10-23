"""Script exécuté DANS la sandbox. Autonome : bibliothèque standard et DuckDB uniquement.

Lit un travail JSON (tables d'échantillon, modèles SQL avant et après correctif, contrôles),
exécute tout dans une base DuckDB en mémoire et écrit un rapport JSON sur la sortie standard.
Ne lit ni n'écrit rien d'autre : la sandbox n'a pas de réseau.
"""

import json
import sys
import time
from collections import Counter
from typing import Any

import duckdb

SAMPLE_ROWS_IN_REPORT = 5


def _duck_type(values: list[Any]) -> str:
    kinds = {type(v) for v in values if v is not None}
    if kinds == {bool}:
        return "BOOLEAN"
    if kinds and kinds <= {int}:
        return "BIGINT"
    if kinds and kinds <= {int, float}:
        return "DOUBLE"
    return "VARCHAR"


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _load(con: Any, tables: dict[str, Any]) -> None:
    for name, table in tables.items():
        columns, rows = table["columns"], table["rows"]
        types = [_duck_type([row[i] for row in rows]) for i in range(len(columns))]
        definition = ", ".join(f"{_quote(c)} {t}" for c, t in zip(columns, types, strict=True))
        # Identifiants échappés par _quote, types choisis parmi une liste fermée.
        con.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
            f"create or replace table {_quote(name)} ({definition})"
        )
        if rows:
            placeholders = ", ".join("?" for _ in columns)
            insert = f"insert into {_quote(name)} values ({placeholders})"  # noqa: S608 (identifiant échappé)
            con.executemany(insert, rows)


def _run(tables: dict[str, Any], sql: str) -> dict[str, Any]:
    con = duckdb.connect(":memory:")
    try:
        _load(con, tables)
        started = time.perf_counter()
        cursor = con.execute(sql)
        columns = [d[0] for d in cursor.description]
        rows = cursor.fetchall()
        return {
            "ok": True,
            "columns": columns,
            "row_count": len(rows),
            "rows": rows,
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
        }
    except duckdb.Error as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}".splitlines()[0][:1000]}
    finally:
        con.close()


def _multiset(rows: list[Any]) -> Counter[str]:
    return Counter(json.dumps(list(row), default=str) for row in rows)


def _public(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    public = {k: v for k, v in result.items() if k != "rows"}
    if result.get("ok"):
        public["sample_rows"] = [list(r) for r in result["rows"][:SAMPLE_ROWS_IN_REPORT]]
    return public


def _check(name: str, passed: bool | None, detail: str) -> dict[str, Any]:
    return {"name": name, "passed": passed, "detail": detail}


def run_job(job: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    tables, healthy = job["tables"], job.get("healthy_tables")
    target = next(m for m in job["models"] if m["role"] == "target")
    quarantine = next((m for m in job["models"] if m["role"] == "quarantine"), None)

    before = _run(tables, target["before"]) if target.get("before") else None
    after = _run(tables, target["after"])
    quarantined = _run(tables, quarantine["after"]) if quarantine else None
    checks = [
        _check(
            "reproduction",
            None if before is None else not before["ok"],
            "le modèle d'origine échoue sur l'échantillon"
            if before is not None and not before["ok"]
            else "panne non reproduite dans DuckDB (elle peut survenir au chargement)",
        ),
        _check(
            "corrected_model_runs",
            after["ok"] and (quarantined is None or quarantined["ok"]),
            after.get("error") or (quarantined or {}).get("error") or "le modèle corrigé s'exécute",
        ),
    ]

    expected = job.get("expected_columns")
    healthy_before = _run(healthy, target["before"]) if healthy and target.get("before") else None
    if expected is None and healthy_before is not None and healthy_before["ok"]:
        expected = healthy_before["columns"]
    if after["ok"] and expected is not None:
        same = [c.lower() for c in after["columns"]] == [c.lower() for c in expected]
        checks.append(
            _check("output_schema", same, f"attendu {expected}, obtenu {after['columns']}")
        )
    else:
        checks.append(_check("output_schema", None, "schéma attendu inconnu"))

    if healthy and healthy_before is not None and healthy_before["ok"]:
        healthy_after = _run(healthy, target["after"])
        equal = healthy_after["ok"] and _multiset(healthy_after["rows"]) == _multiset(
            healthy_before["rows"]
        )
        checks.append(
            _check(
                "no_regression",
                equal,
                "sortie identique sur les données saines"
                if equal
                else "la sortie change sur les données saines",
            )
        )
    else:
        checks.append(_check("no_regression", None, "pas d'échantillon sain fourni"))

    if (
        quarantined is not None
        and before is not None
        and before["ok"]
        and after["ok"]
        and quarantined["ok"]
    ):
        conserved = _multiset(after["rows"]) + _multiset(quarantined["rows"]) == _multiset(
            before["rows"]
        )
        checks.append(
            _check(
                "no_row_lost",
                conserved,
                f"{after['row_count']} gardées + {quarantined['row_count']} en quarantaine "
                f"sur {before['row_count']}",
            )
        )

    for assertion in job.get("assertions", []):
        if not after["ok"]:
            checks.append(_check(assertion["type"], False, "modèle corrigé en échec"))
            continue
        columns = [c.lower() for c in after["columns"]]
        if assertion["type"] == "not_null":
            column = assertion["column"].lower()
            if column not in columns:
                checks.append(_check("not_null", False, f"colonne {column} absente de la sortie"))
                continue
            index = columns.index(column)
            nulls = sum(1 for row in after["rows"] if row[index] is None)
            checks.append(
                _check("not_null", nulls == 0, f"{nulls} valeur(s) nulle(s) dans {column}")
            )
        elif assertion["type"] == "unique_key":
            keys = [c.strip().lower() for c in assertion["columns"].split(",")]
            missing = [k for k in keys if k not in columns]
            if missing:
                checks.append(_check("unique_key", False, f"clé absente de la sortie : {missing}"))
                continue
            indexes = [columns.index(k) for k in keys]
            seen = Counter(
                json.dumps([row[i] for i in indexes], default=str) for row in after["rows"]
            )
            repeated = sum(n - 1 for n in seen.values() if n > 1)
            checks.append(
                _check("unique_key", repeated == 0, f"{repeated} doublon(s) sur la clé {keys}")
            )
        elif assertion["type"] == "no_duplicate_rows":
            duplicates = sum(n - 1 for n in _multiset(after["rows"]).values() if n > 1)
            checks.append(
                _check("no_duplicate_rows", duplicates == 0, f"{duplicates} ligne(s) en double")
            )

    decided = [
        c["passed"] for c in checks if c["name"] != "reproduction" and c["passed"] is not None
    ]
    return {
        "passed": bool(decided) and all(decided),
        "checks": checks,
        "outputs": {
            "before": _public(before),
            "after": _public(after),
            "quarantine": _public(quarantined),
        },
        "inputs": {
            name: {"columns": t["columns"], "row_count": len(t["rows"])}
            for name, t in tables.items()
        },
        "metrics": {
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "duckdb": duckdb.__version__,
        },
    }


def main() -> None:
    with open(sys.argv[1], encoding="utf-8") if len(sys.argv) > 1 else sys.stdin as source:
        job = json.load(source)
    json.dump(run_job(job), sys.stdout, default=str, ensure_ascii=False)


if __name__ == "__main__":
    main()
