# ruff: noqa: E501
import pytest

from autorepair_core.fixes.static_check import (
    StaticCheckError,
    check_changes,
    check_path,
    check_python,
    check_sql,
)
from autorepair_core.fixes.workspace import FileChange


@pytest.mark.parametrize(
    "sql",
    [
        "select a from {{ ref('orders') }}",
        "{{ config(materialized='table') }}\nwith x as (select * from {{ source('raw', 'o') }}) select distinct a from x",
        "select cast(replace(a, ',', '.') as numeric) as a from t union all select 1",
    ],
)
def test_read_only_sql_passes(sql: str) -> None:
    check_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "drop table orders",
        "delete from orders",
        "insert into audit select * from orders",
        "copy orders to '/tmp/x.csv'",
        "select pg_read_file('/etc/passwd')",
        "select * from dblink('host=evil', 'select 1') as t(a int)",
        "select current_setting('app.tenant_id')",
        "select 1; drop table x",
        "select '{{ env_var(\"DB_PASSWORD\") }}' as leak",
        "{% set rows = run_query('select * from secrets') %} select 1",
    ],
)
def test_dangerous_sql_is_refused(sql: str) -> None:
    with pytest.raises(StaticCheckError):
        check_sql(sql)


@pytest.mark.parametrize(
    "code",
    [
        "import os\nos.system('curl evil')",
        "import subprocess",
        "from urllib.request import urlopen",
        "import requests",
        "x = __import__('os')",
        "eval('1+1')",
        "open('/etc/passwd').read()",
        "import pandas as pd\npd.io.common.os.environ['KEY']",
    ],
)
def test_dangerous_python_is_refused(code: str) -> None:
    with pytest.raises(StaticCheckError):
        check_python(code)


def test_ordinary_pandas_passes() -> None:
    check_python(
        "import pandas as pd\n\ndef transform(df):\n    return df.rename(columns={'a': 'b'})\n"
    )


@pytest.mark.parametrize(
    "path",
    [
        "../etc/x.sql",
        "/abs.sql",
        ".github/workflows/ci.yml",
        "profiles.yml",
        "models/x.sh",
        "a/.hidden/b.sql",
    ],
)
def test_protected_paths(path: str) -> None:
    with pytest.raises(StaticCheckError):
        check_path(path)


def test_changes_are_all_checked() -> None:
    check_changes([FileChange("models/a.sql", "select 1", "select 2")])
    with pytest.raises(StaticCheckError):
        check_changes(
            [
                FileChange("models/a.sql", "x", "select 1"),
                FileChange("models/b.sql", None, "drop table a"),
            ]
        )
    with pytest.raises(StaticCheckError):
        check_changes([])
