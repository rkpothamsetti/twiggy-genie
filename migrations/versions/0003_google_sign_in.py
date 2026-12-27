"""Sign in with Google."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _replace_check(table: str, name: str, rule: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, rule)


def upgrade() -> None:
    op.add_column("users", sa.Column("google_id", sa.String(length=255), nullable=True))
    op.create_unique_constraint(op.f("uq_users_google_id"), "users", ["google_id"])
    _replace_check(
        "users",
        "ck_users_real_user_has_login",
        "is_eval OR (email IS NOT NULL AND (password_hash IS NOT NULL OR google_id IS NOT NULL))",
    )
    _replace_check(
        "auth_tokens", "ck_auth_tokens_kind", "kind IN ('web', 'mcp', 'eval', 'internal', 'new')"
    )


def downgrade() -> None:
    # The old rules have no place for these rows.
    op.execute("DELETE FROM auth_tokens WHERE kind = 'new'")
    op.execute("DELETE FROM users WHERE NOT is_eval AND password_hash IS NULL")
    _replace_check(
        "auth_tokens", "ck_auth_tokens_kind", "kind IN ('web', 'mcp', 'eval', 'internal')"
    )
    _replace_check(
        "users",
        "ck_users_real_user_has_login",
        "is_eval OR (email IS NOT NULL AND password_hash IS NOT NULL)",
    )
    op.drop_constraint(op.f("uq_users_google_id"), "users", type_="unique")
    op.drop_column("users", "google_id")
