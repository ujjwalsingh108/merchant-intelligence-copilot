"""PR-003 tenant context and company data sources.

Revision ID: 20261231_0002
Revises: 20261230_0001
"""

import sqlalchemy as sa

from alembic import op

revision = "20261231_0002"
down_revision = "20261230_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "auth_sessions",
        sa.Column("active_company_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "fk_auth_sessions_active_company",
        "auth_sessions",
        "companies",
        ["active_company_id"],
        ["id"],
    )

    uuid_type = sa.String(length=36)
    op.create_table(
        "company_data_sources",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("company_id", uuid_type, sa.ForeignKey("companies.id"), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("schema_name", sa.String(128), nullable=True),
        sa.Column("database_role_name", sa.String(128), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('demo_olist', 'tenant_schema')",
            name="ck_company_data_sources_kind",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'disabled')",
            name="ck_company_data_sources_status",
        ),
        sa.CheckConstraint(
            "schema_name IS NULL OR schema_name ~ '^[A-Za-z_][A-Za-z0-9_$]{0,63}$'",
            name="ck_company_data_sources_schema_name",
        ),
        sa.CheckConstraint(
            "database_role_name IS NULL OR database_role_name ~ '^[A-Za-z_][A-Za-z0-9_$]{0,63}$'",
            name="ck_company_data_sources_role_name",
        ),
    )
    op.create_index(
        "ix_company_data_sources_company",
        "company_data_sources",
        ["company_id"],
        unique=False,
    )
    op.create_index(
        "ix_company_data_sources_company_default",
        "company_data_sources",
        ["company_id", "is_default"],
        unique=False,
    )

    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX ux_company_data_sources_default "
            "ON company_data_sources(company_id) "
            "WHERE is_default = true"
        )
    )

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table in (
            "companies",
            "company_data_sources",
            "memberships",
            "audit_events",
        ):
            op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                "CREATE POLICY company_isolation_companies "
                "ON companies "
                "USING (id::text = current_setting('app.company_id', true) "
                "OR id::text IN ("
                "SELECT company_id::text FROM memberships "
                "WHERE user_id::text = current_setting('app.user_id', true)"
                ")) "
                "WITH CHECK (id::text = current_setting('app.company_id', true))"
            )
        )
        for table in ("users", "auth_action_tokens", "email_deliveries"):
            op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                "CREATE POLICY user_self_isolation "
                "ON users "
                "USING (id::text = current_setting('app.user_id', true) "
                "OR current_setting('app.auth_lookup', true) = 'true') "
                "WITH CHECK (id::text = current_setting('app.user_id', true))"
            )
        )
        op.execute(
            sa.text(
                "CREATE POLICY action_token_user_isolation "
                "ON auth_action_tokens "
                "USING (user_id::text = current_setting('app.user_id', true) "
                "OR current_setting('app.auth_lookup', true) = 'true') "
                "WITH CHECK (user_id::text = current_setting('app.user_id', true))"
            )
        )
        op.execute(
            sa.text(
                "CREATE POLICY email_delivery_user_isolation "
                "ON email_deliveries "
                "USING (user_id::text = current_setting('app.user_id', true) "
                "OR current_setting('app.auth_lookup', true) = 'true') "
                "WITH CHECK (user_id::text = current_setting('app.user_id', true))"
            )
        )
        op.execute(
            sa.text(
                "CREATE POLICY company_isolation_company_data_sources "
                "ON company_data_sources "
                "USING (company_id::text = current_setting('app.company_id', true)) "
                "WITH CHECK (company_id::text = current_setting('app.company_id', true))"
            )
        )
        op.execute(
            sa.text(
                "CREATE POLICY company_isolation_memberships "
                "ON memberships "
                "USING (company_id::text = current_setting('app.company_id', true) "
                "OR user_id::text = current_setting('app.user_id', true)) "
                "WITH CHECK (company_id::text = current_setting('app.company_id', true))"
            )
        )
        op.execute(
            sa.text(
                "CREATE POLICY company_isolation_audit_events "
                "ON audit_events "
                "USING (company_id::text = current_setting('app.company_id', true) "
                "OR actor_user_id::text = current_setting('app.user_id', true) "
                "OR target_user_id::text = current_setting('app.user_id', true) "
                "OR (company_id IS NULL "
                "AND current_setting('app.auth_lookup', true) = 'true')) "
                "WITH CHECK (company_id::text = current_setting('app.company_id', true) "
                "OR actor_user_id::text = current_setting('app.user_id', true) "
                "OR target_user_id::text = current_setting('app.user_id', true) "
                "OR (company_id IS NULL "
                "AND current_setting('app.auth_lookup', true) = 'true'))"
            )
        )
        op.execute(sa.text("ALTER TABLE auth_sessions ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text("ALTER TABLE auth_sessions FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                "CREATE POLICY user_session_isolation "
                "ON auth_sessions "
                "USING (user_id::text = current_setting('app.user_id', true) "
                "OR current_setting('app.auth_lookup', true) = 'true') "
                "WITH CHECK (user_id::text = current_setting('app.user_id', true))"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for table, policy in (
            ("companies", "company_isolation_companies"),
            ("company_data_sources", "company_isolation_company_data_sources"),
            ("memberships", "company_isolation_memberships"),
            ("audit_events", "company_isolation_audit_events"),
            ("auth_sessions", "user_session_isolation"),
            ("users", "user_self_isolation"),
            ("auth_action_tokens", "action_token_user_isolation"),
            ("email_deliveries", "email_delivery_user_isolation"),
        ):
            op.execute(sa.text(f'DROP POLICY IF EXISTS "{policy}" ON "{table}"'))
            op.execute(sa.text(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY'))
    op.drop_index("ix_company_data_sources_company_default", table_name="company_data_sources")
    op.drop_index("ix_company_data_sources_company", table_name="company_data_sources")
    op.drop_table("company_data_sources")
    op.drop_constraint(
        "fk_auth_sessions_active_company",
        "auth_sessions",
        type_="foreignkey",
    )
    op.drop_column("auth_sessions", "active_company_id")
