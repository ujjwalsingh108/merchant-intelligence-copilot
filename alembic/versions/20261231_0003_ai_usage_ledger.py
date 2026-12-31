"""Create company-scoped AI usage ledger.

Revision ID: 20261231_0003
Revises: 20261231_0002
"""

import re

import sqlalchemy as sa

from alembic import op
from app.core.config import settings

revision = "20261231_0003"
down_revision = "20261231_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    uuid_type = sa.String(length=36)
    op.create_table(
        "ai_usage_ledger",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("company_id", uuid_type, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("user_id", uuid_type, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "data_source_id",
            uuid_type,
            sa.ForeignKey("company_data_sources.id"),
            nullable=True,
        ),
        sa.Column("request_id", sa.String(128), nullable=True),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(256), nullable=False),
        sa.Column("prompt_template_id", sa.String(128), nullable=False),
        sa.Column("prompt_template_version", sa.String(64), nullable=False),
        sa.Column("prompt_hash", sa.String(64), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Numeric(14, 8), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("pricing_version", sa.String(32), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("error_category", sa.String(64), nullable=True),
        sa.Column("cache_hit", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_ai_usage_ledger_company_created",
        "ai_usage_ledger",
        ["company_id", "created_at"],
    )
    op.create_index("ix_ai_usage_ledger_request", "ai_usage_ledger", ["request_id"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute(sa.text("ALTER TABLE ai_usage_ledger ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text("ALTER TABLE ai_usage_ledger FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                "CREATE POLICY company_isolation_ai_usage_ledger "
                "ON ai_usage_ledger "
                "USING (company_id::text = current_setting('app.company_id', true)) "
                "WITH CHECK (company_id::text = current_setting('app.company_id', true))"
            )
        )
        runtime_role = settings.APPLICATION_RUNTIME_DATABASE_ROLE
        if runtime_role and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,62}", runtime_role):
            op.execute(sa.text(f'GRANT INSERT ON ai_usage_ledger TO "{runtime_role}"'))


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            sa.text("DROP POLICY IF EXISTS company_isolation_ai_usage_ledger ON ai_usage_ledger")
        )
        op.execute(sa.text("ALTER TABLE ai_usage_ledger DISABLE ROW LEVEL SECURITY"))
    op.drop_index("ix_ai_usage_ledger_request", table_name="ai_usage_ledger")
    op.drop_index("ix_ai_usage_ledger_company_created", table_name="ai_usage_ledger")
    op.drop_table("ai_usage_ledger")
