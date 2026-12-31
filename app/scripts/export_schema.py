from pathlib import Path

from sqlalchemy import Engine, create_engine, inspect, text

from app.core.config import settings
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)

OUTPUT_PATH = Path("app/data/schema_dictionary.md")


def build_schema_dictionary(engine: Engine) -> str:
    inspector = inspect(engine)
    tables = sorted(inspector.get_table_names(schema="public"))

    lines: list[str] = [
        "# Olist E-Commerce Database Schema Dictionary",
        "",
        "Use only the tables and columns listed below when generating PostgreSQL queries.",
        "",
    ]

    with engine.connect() as conn:
        for table in tables:
            count_result = conn.execute(text(f"SELECT COUNT(*) FROM {table}"))
            row_count = int(count_result.scalar_one())

            pk_cols = set(
                inspector.get_pk_constraint(table, schema="public").get("constrained_columns", [])
            )
            fks = inspector.get_foreign_keys(table, schema="public")
            fk_map: dict[str, str] = {}
            for fk in fks:
                ref_table = fk["referred_table"]
                ref_cols = fk["referred_columns"]
                for col, ref_col in zip(fk["constrained_columns"], ref_cols, strict=False):
                    fk_map[col] = f"{ref_table}.{ref_col}"

            lines.append(f"## Table: `{table}` ({row_count:,} rows)")
            for col_info in inspector.get_columns(table, schema="public"):
                col_name = col_info["name"]
                col_type = str(col_info["type"])
                tags: list[str] = []
                if col_name in pk_cols:
                    tags.append("PK")
                if col_name in fk_map:
                    tags.append(f"FK -> {fk_map[col_name]}")
                tag_str = f" [{', '.join(tags)}]" if tags else ""
                lines.append(f"- `{col_name}` ({col_type}){tag_str}")
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_schema(output_path: Path = OUTPUT_PATH, engine: Engine | None = None) -> Path:
    db_engine = engine or create_engine(settings.analytics_admin_sync_database_url)
    content = build_schema_dictionary(db_engine)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    logger.info("Exported schema dictionary to %s", output_path)
    return output_path


if __name__ == "__main__":
    setup_logging(settings.LOG_LEVEL)
    export_schema()
