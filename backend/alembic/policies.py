"""Row-level security policies for tenant tables added after 20261208_row_level_security, which defines the app_*() functions.

`mine` therapist's own rows; `client_read` / `client_write` the signed-in client's own rows; `owner` the practice owner may
reach the practice's rows (never clinical tables); `public` a listed practice's rows are readable by anyone."""
from __future__ import annotations

from alembic import op

ROLE = "app_user"
_PUBLIC = "EXISTS (SELECT 1 FROM practices p WHERE p.id = {t}.practice_id AND p.verified AND p.status = 'published')"


def add_policy(table: str, *, mine: str, client_read: str | None = None, client_write: str | None = None, owner: bool = False,
               public: bool = False) -> None:
    def expr(write: bool) -> str:
        parts = ["app_role() = 'system'"]
        if owner:
            parts.append(f"(app_role() = 'practice_owner' AND {table}.practice_id = ANY (app_practice_ids()))")
        # stricter than the first set of policies: a colleague in the same practice sees nothing either
        parts.append(f"(app_role() = 'therapist' AND ({mine}))")
        client = client_write if write else client_read
        if client:
            parts.append(f"(app_role() = 'client' AND ({client}))")
        if public and not write:
            parts.append("(" + _PUBLIC.format(t=table) + ")")
        return " OR ".join(parts)

    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_access ON {table} AS PERMISSIVE FOR ALL TO {ROLE} USING ({expr(False)}) WITH CHECK ({expr(True)})")
