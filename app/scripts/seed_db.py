# Script to load Olist CSVs into Postgres

import argparse
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, create_engine, text

from app.core.config import settings
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)

SCHEMA_FILE = Path("app/data/olist_schema.sql")

# Ordered parent-first to satisfy foreign key constraints
TABLE_CSV_MAP: list[tuple[str, str]] = [
    ("customers", "olist_customers_dataset.csv"),
    ("sellers", "olist_sellers_dataset.csv"),
    ("product_category_name_translation", "product_category_name_translation.csv"),
    ("products", "olist_products_dataset.csv"),
    ("orders", "olist_orders_dataset.csv"),
    ("order_items", "olist_order_items_dataset.csv"),
    ("order_payments", "olist_order_payments_dataset.csv"),
    ("order_reviews", "olist_order_reviews_dataset.csv"),
]

TIMESTAMP_COLUMNS: dict[str, list[str]] = {
    "orders": [
        "order_purchase_timestamp",
        "order_approved_at",
        "order_delivered_carrier_date",
        "order_delivered_customer_date",
        "order_estimated_delivery_date",
    ],
    "order_items": ["shipping_limit_date"],
    "order_reviews": ["review_creation_date", "review_answer_timestamp"],
}


def apply_schema(engine: Engine, schema_path: Path = SCHEMA_FILE) -> None:
    ddl = schema_path.read_text(encoding="utf-8")
    with engine.begin() as conn:
        for statement in ddl.split(";"):
            stmt = statement.strip()
            if stmt:
                conn.execute(text(stmt))
    logger.info("Applied schema from %s", schema_path)


def clean_dataframe(table_name: str, df: pd.DataFrame) -> pd.DataFrame:
    cleaned = df.copy()
    for col in TIMESTAMP_COLUMNS.get(table_name, []):
        if col in cleaned.columns:
            cleaned[col] = pd.to_datetime(cleaned[col], errors="coerce")

    # Raw Olist order_reviews CSV contains duplicate review_id values
    if table_name == "order_reviews" and "review_id" in cleaned.columns:
        cleaned = cleaned.drop_duplicates(subset=["review_id"], keep="first")

    return cleaned


def get_row_count(engine: Engine, table_name: str) -> int:
    with engine.connect() as conn:
        result = conn.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
        return int(result.scalar_one())


def seed_database(
    data_dir: Path,
    engine: Engine | None = None,
    reset: bool = False,
    chunksize: int = 5000,
) -> dict[str, int]:
    db_engine = engine or create_engine(settings.analytics_admin_sync_database_url)
    apply_schema(db_engine)

    if reset:
        with db_engine.begin() as conn:
            for table_name, _ in reversed(TABLE_CSV_MAP):
                conn.execute(text(f"TRUNCATE TABLE {table_name} CASCADE"))
        logger.info("Truncated all Olist tables for reset")

    row_counts: dict[str, int] = {}
    for table_name, csv_filename in TABLE_CSV_MAP:
        existing_rows = get_row_count(db_engine, table_name)
        if existing_rows > 0:
            logger.info("Skipping %s (already has %d rows)", table_name, existing_rows)
            row_counts[table_name] = existing_rows
            continue

        csv_path = data_dir / csv_filename
        if not csv_path.exists():
            msg = f"Missing required CSV file: {csv_path}"
            raise FileNotFoundError(msg)

        df = pd.read_csv(csv_path)
        df = clean_dataframe(table_name, df)
        df.to_sql(
            table_name,
            db_engine,
            if_exists="append",
            index=False,
            chunksize=chunksize,
            method="multi",
        )
        final_count = get_row_count(db_engine, table_name)
        row_counts[table_name] = final_count
        logger.info("Loaded %d rows into %s", final_count, table_name)

    return row_counts


def main() -> None:
    setup_logging(settings.LOG_LEVEL)
    parser = argparse.ArgumentParser(description="Seed Olist dataset into PostgreSQL.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("app/data/raw"),
        help="Directory containing raw Olist CSV files.",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Truncate existing tables before seeding.",
    )
    args = parser.parse_args()
    seed_database(data_dir=args.data_dir, reset=args.reset)


if __name__ == "__main__":
    main()
