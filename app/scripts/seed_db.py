"""Load the local/demo Olist dataset into its separate analytics database."""

import argparse
import re
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)

SCHEMA_FILE = Path("app/data/olist_schema.sql")
OLIST_SCHEMA_VERSION = "olist-demo-v1"
ALLOWED_PROFILES = {"demo", "test"}
ALLOWED_APP_ENVIRONMENTS = {"local", "test"}
ALLOWED_ENVIRONMENTS = {"local", "docker", "test"}
ALLOWED_DATABASE_HOSTS = {"localhost", "127.0.0.1", "host.docker.internal"}
FORBIDDEN_DATABASE_NAME_PARTS = {
    "customer",
    "customers",
    "prod",
    "production",
    "stage",
    "staging",
}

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
    logger.info("Applied Olist schema version %s", OLIST_SCHEMA_VERSION)


def clean_dataframe(table_name: str, df: pd.DataFrame) -> pd.DataFrame:
    cleaned = df.copy()
    for col in TIMESTAMP_COLUMNS.get(table_name, []):
        if col in cleaned.columns:
            cleaned[col] = pd.to_datetime(cleaned[col], errors="coerce")

    if table_name == "order_reviews" and "review_id" in cleaned.columns:
        cleaned = cleaned.drop_duplicates(subset=["review_id"], keep="first")

    return cleaned


def get_row_count(engine: Engine, table_name: str) -> int:
    if table_name not in {table for table, _ in TABLE_CSV_MAP}:
        raise ValueError("Unsupported Olist table")
    with engine.connect() as conn:
        result = conn.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
        return int(result.scalar_one())


def validate_seed_request(
    *,
    profile: str,
    mode: str,
    reset: bool,
    confirm_reset: bool,
    app_env: str,
    environment: str,
    allow_destructive_reset: bool,
    database_url: str,
) -> None:
    normalized_profile = profile.strip().lower()
    if normalized_profile not in ALLOWED_PROFILES:
        raise ValueError("Seeding requires the explicit demo or test profile")
    if mode not in {"schema", "data"}:
        raise ValueError("Seed mode must be schema or data")
    if app_env.strip().lower() not in ALLOWED_APP_ENVIRONMENTS:
        raise ValueError("Olist seeding is disabled outside local/test application environments")
    if environment.strip().lower() not in ALLOWED_ENVIRONMENTS:
        raise ValueError("Olist seeding is disabled outside local/test deployments")

    url = make_url(database_url)
    hostname = (url.host or "").lower()
    database_name = (url.database or "").lower()
    if url.drivername.split("+", 1)[0] != "postgresql" or hostname not in ALLOWED_DATABASE_HOSTS:
        raise ValueError("Olist seeding requires a local PostgreSQL analytics database")
    database_name_tokens = set(re.split(r"[^a-z0-9]+", database_name))
    if database_name_tokens & FORBIDDEN_DATABASE_NAME_PARTS:
        raise ValueError("Olist seeding is disabled for customer, staging, or production databases")

    if reset:
        if not allow_destructive_reset:
            raise ValueError("Reset requires ALLOW_DESTRUCTIVE_SEED_RESET=true")
        if not confirm_reset:
            raise ValueError("Reset requires the explicit --confirm-reset flag")
        if mode != "data":
            raise ValueError("Reset is only valid with data mode")
    elif confirm_reset:
        raise ValueError("--confirm-reset requires --reset")


def _assert_schema_exists(engine: Engine) -> None:
    existing_tables = set(inspect(engine).get_table_names(schema="public"))
    missing = {table for table, _ in TABLE_CSV_MAP} - existing_tables
    if missing:
        missing_names = ", ".join(sorted(missing))
        raise RuntimeError(
            f"Olist schema is incomplete ({missing_names}); run seed mode 'schema' first"
        )


def seed_database(
    data_dir: Path,
    engine: Engine | None = None,
    reset: bool = False,
    chunksize: int = 5000,
    *,
    profile: str | None = None,
    mode: str = "data",
    confirm_reset: bool = False,
    dry_run: bool = False,
) -> dict[str, int]:
    database_url = settings.analytics_admin_sync_database_url
    seed_profile = profile if profile is not None else settings.SEED_PROFILE
    validate_seed_request(
        profile=seed_profile,
        mode=mode,
        reset=reset,
        confirm_reset=confirm_reset,
        app_env=settings.APP_ENV,
        environment=settings.ENVIRONMENT,
        allow_destructive_reset=settings.ALLOW_DESTRUCTIVE_SEED_RESET,
        database_url=database_url,
    )

    if dry_run:
        logger.info(
            "Seed dry run: profile=%s mode=%s reset=%s schema_version=%s",
            seed_profile,
            mode,
            reset,
            OLIST_SCHEMA_VERSION,
        )
        return {}

    db_engine = engine or create_engine(database_url)
    owns_engine = engine is None
    try:
        if mode == "schema":
            apply_schema(db_engine)
            return {}

        _assert_schema_exists(db_engine)
        if reset:
            with db_engine.begin() as conn:
                for table_name, _ in reversed(TABLE_CSV_MAP):
                    conn.execute(text(f"TRUNCATE TABLE {table_name} CASCADE"))
            logger.info("Truncated Olist tables for explicitly confirmed local/test reset")

        row_counts: dict[str, int] = {}
        for table_name, csv_filename in TABLE_CSV_MAP:
            existing_rows = get_row_count(db_engine, table_name)
            if existing_rows > 0:
                logger.info("Skipping %s (already has %d rows)", table_name, existing_rows)
                row_counts[table_name] = existing_rows
                continue

            csv_path = data_dir / csv_filename
            if not csv_path.exists():
                raise FileNotFoundError(f"Missing required CSV file: {csv_path}")

            df = clean_dataframe(table_name, pd.read_csv(csv_path))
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
    finally:
        if owns_engine:
            db_engine.dispose()


def main() -> None:
    setup_logging(settings.LOG_LEVEL)
    parser = argparse.ArgumentParser(description="Seed local/demo Olist schema or data.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("app/data/raw"),
        help="Directory containing raw Olist CSV files.",
    )
    parser.add_argument("--profile", choices=sorted(ALLOWED_PROFILES), default=None)
    parser.add_argument("--mode", choices=("schema", "data"), required=True)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--confirm-reset", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    try:
        seed_database(
            data_dir=args.data_dir,
            profile=args.profile,
            mode=args.mode,
            reset=args.reset,
            confirm_reset=args.confirm_reset,
            dry_run=args.dry_run,
        )
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
