"""Create the first organization owner from environment variables.

Run once from services/api after applying migrations.
"""
import os

from sqlalchemy import select

from app.database import SessionLocal
from app.models import Membership, Organization, User
from app.security import hash_password


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required environment variable: {name}")
    return value


def main() -> None:
    org_name = required("BOOTSTRAP_ORG_NAME")
    org_slug = required("BOOTSTRAP_ORG_SLUG").lower()
    email = required("BOOTSTRAP_ADMIN_EMAIL").lower()
    display_name = required("BOOTSTRAP_ADMIN_NAME")
    password = required("BOOTSTRAP_ADMIN_PASSWORD")
    if len(password) < 14:
        raise SystemExit("BOOTSTRAP_ADMIN_PASSWORD must be at least 14 characters")

    with SessionLocal.begin() as db:
        if db.scalar(select(Organization).where(Organization.slug == org_slug)):
            raise SystemExit("Organization slug already exists; bootstrap is not repeatable")
        if db.scalar(select(User).where(User.email == email)):
            raise SystemExit("Admin email already exists; bootstrap is not repeatable")

        organization = Organization(name=org_name, slug=org_slug)
        user = User(email=email, display_name=display_name, password_hash=hash_password(password))
        db.add_all([organization, user])
        db.flush()
        db.add(Membership(organization_id=organization.id, user_id=user.id, role="owner"))
    print(f"Created organization '{org_slug}' and owner '{email}'.")


if __name__ == "__main__":
    main()
