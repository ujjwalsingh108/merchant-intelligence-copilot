from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

from app.scripts.export_schema import build_schema_dictionary
from app.scripts.seed_db import SCHEMA_FILE, TABLE_CSV_MAP, clean_dataframe, seed_database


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
        patch("app.scripts.seed_db.apply_schema") as mock_apply,
        patch("app.scripts.seed_db.get_row_count", return_value=100),
    ):
        counts = seed_database(data_dir=tmp_path, engine=mock_engine, reset=False)

    mock_apply.assert_called_once_with(mock_engine)
    assert len(counts) == len(TABLE_CSV_MAP)
    assert all(count == 100 for count in counts.values())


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