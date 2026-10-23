import pytest

from autorepair_core.privacy.masking import (
    Masker,
    describe_columns,
    is_sensitive_column,
    prepare_sample,
)


@pytest.mark.parametrize(
    ("text", "leaked"),
    [
        ("contact: jean.dupont@exemple.fr", "jean.dupont@exemple.fr"),
        ("iban FR76 3000 6000 0112 3456 7890 189", "3000 6000 0112"),
        ("carte 4111 1111 1111 1111", "4111 1111 1111 1111"),
        ("appeler le 06 12 34 56 78", "06 12 34 56 78"),
        ("tel +33 6 12 34 56 78", "6 12 34 56 78"),
        ("hôte 192.168.10.24", "192.168.10.24"),
        ("OPENAI_API_KEY=sk-abcdefghijklmnopqrstuvwx", "sk-abcdefghijklmnopqrstuvwx"),
        ("password=Hunter2!", "Hunter2!"),
        ("postgresql://etl:S3cr3t@db.internal:5432/prod", "S3cr3t"),
        (
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456",
            "abcdefghijklmnopqrstuvwxyz123456",
        ),
        ("clé ark_0123456789ab_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "AAAAAAAAAAAAAAAAAAAAAAAA"),
    ],
)
def test_sensitive_values_never_leave(text: str, leaked: str) -> None:
    assert leaked not in Masker().text(text)


def test_useful_content_is_kept() -> None:
    message = 'invalid input syntax for type date: "23/10/2026" in column order_date, line 4'
    assert Masker().text(message) == message
    # Un nombre qui échoue au contrôle de Luhn n'est pas une carte.
    assert Masker().text("order 1234 5678 9012 3456") == "order 1234 5678 9012 3456"


def test_tokens_are_stable_within_one_send() -> None:
    masker = Masker()
    masked = masker.text("a@x.fr puis b@x.fr puis a@x.fr")
    assert masked == "<EMAIL_1> puis <EMAIL_2> puis <EMAIL_1>"


def test_sensitive_columns_by_name_and_by_tenant_marking() -> None:
    assert is_sensitive_column("customer_email")
    assert is_sensitive_column("Nom")
    assert not is_sensitive_column("order_id")
    assert not is_sensitive_column("amount_eur")
    assert is_sensitive_column("loyalty_level", marked=["LOYALTY_LEVEL"])


def test_sample_levels() -> None:
    tables = {
        "orders": (
            ["order_id", "customer_email", "comment"],
            [[1, "a@x.fr", "rappeler au 06 12 34 56 78"], [2, None, "token=abc123xyz"]],
        )
    }

    metadata = prepare_sample(tables, "metadata", Masker())
    assert "rows" not in metadata["orders"]
    assert metadata["orders"]["columns"][1] == {
        "column": "customer_email",
        "types": ["str"],
        "rows": 2,
        "nulls": 1,
        "distinct": 1,
        "max_length": 6,
    }

    masked = prepare_sample(tables, "masked", Masker())["orders"]["rows"]
    assert masked[0][:2] == [1, "<CUSTOMER_EMAIL_1>"]
    assert "06 12" not in masked[0][2] and masked[1][1] is None
    assert "abc123xyz" not in masked[1][2]

    raw = prepare_sample(tables, "raw", Masker())["orders"]["rows"]
    assert raw[0][1] == "a@x.fr"  # brut : données conservées…
    assert "abc123xyz" not in raw[1][2]  # …mais jamais les secrets


def test_describe_columns_has_no_values() -> None:
    stats = describe_columns(["email"], [["secret@x.fr"]])
    assert "secret@x.fr" not in str(stats)
