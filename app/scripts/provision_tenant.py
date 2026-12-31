import argparse
import uuid

from sqlalchemy import create_engine

from app.auth.tenant_provisioner import provision_demo_reader, provision_tenant
from app.core.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision a PR-003 tenant schema and role")
    parser.add_argument("--company-id")
    parser.add_argument("--name")
    parser.add_argument("--schema-name")
    parser.add_argument("--role-name")
    parser.add_argument("--demo-role", action="store_true")
    args = parser.parse_args()

    if not settings.ANALYTICS_DATABASE_ADMIN_URL:
        parser.error("ANALYTICS_DATABASE_ADMIN_URL is required for tenant provisioning")
    analytics_engine = create_engine(settings.analytics_admin_sync_database_url)
    try:
        if args.demo_role:
            provision_demo_reader(
                analytics_engine,
                role_name=settings.DEMO_ANALYTICS_ROLE,
                runtime_role_name=settings.ANALYTICS_RUNTIME_DATABASE_ROLE,
            )
        if not args.demo_role:
            if not settings.APPLICATION_ADMIN_DATABASE_URL:
                parser.error("APPLICATION_ADMIN_DATABASE_URL is required for tenant provisioning")
            if not all((args.company_id, args.name, args.schema_name, args.role_name)):
                parser.error(
                    "--company-id, --name, --schema-name, and --role-name "
                    "are required unless --demo-role is used"
                )
            application_engine = create_engine(settings.application_admin_sync_database_url)
            try:
                source_id = provision_tenant(
                    analytics_engine,
                    application_engine=application_engine,
                    company_id=uuid.UUID(args.company_id),
                    name=args.name,
                    schema_name=args.schema_name,
                    role_name=args.role_name,
                    runtime_role_name=settings.ANALYTICS_RUNTIME_DATABASE_ROLE,
                )
                print(f"Provisioned tenant data source: {source_id}")
            finally:
                application_engine.dispose()
    finally:
        analytics_engine.dispose()


if __name__ == "__main__":
    main()
