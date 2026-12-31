from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from app.scripts.export_schema import build_schema_dictionary
from app.scripts.seed_db import (
    SCHEMA_FILE,
    TABLE_CSV_MAP,
    clean_dataframe,
    seed_database,
    validate_seed_request,
)


def test_schema_sql_contains_all_core_tables_and_fks() -> None:
    ddl = SCHEMA_FILE.read_text(encoding="utf-8")
    expected_tables = [table for table, _ in TABLE_CSV_MAP]
    for table in expected_tables:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in ddl
    assert "REFERENCES customers(customer_id)" in ddl
    assert "REFERENCES orders(order_id)" in ddl
    assert "REFERENCES products(product_id)" in ddl
    assert "REFERENCES sellers(seller_id)" in ddl


def test_clean_dataframe_deduplicates_reviews_and_parses_timestamps() -> None:
    df = pd.DataFrame(
        {
            "review_id": ["r1", "r1", "r2"],
            "order_id": ["o1", "o1", "o2"],
            "review_score": [5, 4, 3],
            "review_creation_date": ["2018-01-01 00:00:00", "2018-01-02 00:00:00", "invalid"],
            "review_answer_timestamp": ["2018-01-03 00:00:00", "2018-01-04 00:00:00", None],
        }
    )
    cleaned = clean_dataframe("order_reviews", df)
    assert len(cleaned) == 2
    assert list(cleaned["review_id"]) == ["r1", "r2"]
    assert pd.api.types.is_datetime64_any_dtype(cleaned["review_creation_date"])
    assert pd.isna(cleaned.iloc[1]["review_creation_date"])


def test_seed_database_skips_already_populated_tables(tmp_path: Path) -> None:
    mock_engine = MagicMock()
    with (
        patch(
            "app.scripts.seed_db.settings.ANALYTICS_DATABASE_ADMIN_URL",
            "postgresql://user@localhost/test_analytics",
        ),
        patch("app.scripts.seed_db.settings.APP_ENV", "local"),
        patch("app.scripts.seed_db.settings.ENVIRONMENT", "local"),
        patch("app.scripts.seed_db.settings.SEED_PROFILE", "demo"),
        patch("app.scripts.seed_db._assert_schema_exists") as mock_schema,
        patch("app.scripts.seed_db.get_row_count", return_value=100),
    ):
        counts = seed_database(data_dir=tmp_path, engine=mock_engine, mode="data")

    mock_schema.assert_called_once_with(mock_engine)
    assert len(counts) == len(TABLE_CSV_MAP)
    assert all(count == 100 for count in counts.values())


def test_schema_mode_applies_schema_without_loading_csvs(tmp_path: Path) -> None:
    mock_engine = MagicMock()
    with (
        patch(
            "app.scripts.seed_db.settings.ANALYTICS_DATABASE_ADMIN_URL",
            "postgresql://user@localhost/test_analytics",
        ),
        patch("app.scripts.seed_db.settings.APP_ENV", "local"),
        patch("app.scripts.seed_db.settings.ENVIRONMENT", "local"),
        patch("app.scripts.seed_db.settings.SEED_PROFILE", "demo"),
        patch("app.scripts.seed_db.apply_schema") as mock_apply,
        patch("app.scripts.seed_db.get_row_count") as mock_count,
    ):
        counts = seed_database(data_dir=tmp_path, engine=mock_engine, mode="schema")

    mock_apply.assert_called_once_with(mock_engine)
    mock_count.assert_not_called()
    assert counts == {}


def test_seed_profile_disabled_by_default() -> None:
    with (
        patch(
            "app.scripts.seed_db.settings.ANALYTICS_DATABASE_ADMIN_URL",
            "postgresql://user@localhost/test_analytics",
        ),
        pytest.raises(ValueError, match="explicit demo or test profile"),
    ):
        seed_database(data_dir=Path("."), dry_run=True, profile="disabled")


def test_seed_request_allows_reset_only_with_both_explicit_guards() -> None:
    validate_seed_request(
        profile="demo",
        mode="data",
        reset=True,
        confirm_reset=True,
        app_env="local",
        environment="local",
        allow_destructive_reset=True,
        database_url="postgresql://user@localhost/olist_demo",
    )


def test_seed_request_allows_a_local_products_database_name() -> None:
    validate_seed_request(
        profile="demo",
        mode="schema",
        reset=False,
        confirm_reset=False,
        app_env="local",
        environment="local",
        allow_destructive_reset=False,
        database_url="postgresql://user@localhost/products_analytics",
    )


@pytest.mark.parametrize(
    (
        "environment",
        "app_env",
        "database_url",
        "reset",
        "allow_destructive_reset",
        "confirm_reset",
        "message",
    ),
    [
        (
            "production",
            "local",
            "postgresql://user@localhost/olist_demo",
            False,
            False,
            False,
            "disabled outside local/test deployments",
        ),
        (
            "local",
            "staging",
            "postgresql://user@localhost/olist_demo",
            False,
            False,
            False,
            "disabled outside local/test application environments",
        ),
        (
            "local",
            "local",
            "postgresql://user@db.example.com/olist_demo",
            False,
            False,
            False,
            "local PostgreSQL",
        ),
        (
            "local",
            "local",
            "postgresql://user@localhost/customer_test",
            False,
            False,
            False,
            "disabled for customer",
        ),
        (
            "local",
            "local",
            "postgresql://user@localhost/olist_production",
            False,
            False,
            False,
            "disabled for customer, staging, or production",
        ),
        (
            "local",
            "local",
            "postgresql://user@localhost/olist_staging",
            False,
            False,
            False,
            "disabled for customer, staging, or production",
        ),
        (
            "local",
            "local",
            "postgresql://user@localhost/olist_demo",
            True,
            False,
            False,
            "ALLOW_DESTRUCTIVE_SEED_RESET=true",
        ),
        (
            "local",
            "local",
            "postgresql://user@localhost/olist_demo",
            True,
            True,
            False,
            "--confirm-reset",
        ),
    ],
)
def test_seed_request_rejects_unsafe_target_or_reset(
    environment: str,
    app_env: str,
    database_url: str,
    reset: bool,
    allow_destructive_reset: bool,
    confirm_reset: bool,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        validate_seed_request(
            profile="demo",
            mode="data",
            reset=reset,
            confirm_reset=confirm_reset,
            app_env=app_env,
            environment=environment,
            allow_destructive_reset=allow_destructive_reset,
            database_url=database_url,
        )


def test_build_schema_dictionary_formats_tables_and_keys() -> None:
    mock_inspector = MagicMock()
    mock_inspector.get_table_names.return_value = ["orders"]
    mock_inspector.get_pk_constraint.return_value = {"constrained_columns": ["order_id"]}
    mock_inspector.get_foreign_keys.return_value = [
        {
            "constrained_columns": ["customer_id"],
            "referred_table": "customers",
            "referred_columns": ["customer_id"],
        }
    ]
    mock_inspector.get_columns.return_value = [
        {"name": "order_id", "type": "VARCHAR(64)"},
        {"name": "customer_id", "type": "VARCHAR(64)"},
    ]

    mock_conn = MagicMock()
    mock_conn.execute.return_value.scalar_one.return_value = 99441
    mock_engine = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    with patch("app.scripts.export_schema.inspect", return_value=mock_inspector):
        output = build_schema_dictionary(mock_engine)

    assert "## Table: `orders` (99,441 rows)" in output
    assert "- `order_id` (VARCHAR(64)) [PK]" in output
    assert "- `customer_id` (VARCHAR(64)) [FK -> customers.customer_id]" in output
