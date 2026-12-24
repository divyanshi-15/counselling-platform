"""Move every encrypted column to the first key in CLINICAL_KEYS: `python -m backend.scripts.reencrypt`.
Run it after adding a key. Remove the old key from CLINICAL_KEYS only when this reports 0 rows on a second run."""
from __future__ import annotations

from backend.app import crypto
from backend.app.db import Base, SessionLocal


def encrypted_columns() -> list[tuple[str, str, str, tuple[str, ...]]]:
    import backend.app.models  # noqa: F401  (registers the tables)

    return [(t.name, c.name, "json" if isinstance(c.type, crypto.EncryptedJSON) else "text", getattr(c.type, "clear", ()))
            for t in Base.metadata.sorted_tables for c in t.columns if isinstance(c.type, (crypto.EncryptedText, crypto.EncryptedJSON))]


def main() -> None:
    total = 0
    with SessionLocal() as db:
        for table, column, kind, clear in encrypted_columns():
            n = crypto.rewrite(db.connection(), table, column, kind, clear)
            db.commit()
            total += n
            print(f"{table}.{column}: {n}")
        crypto.reindex_case_memory(db.connection())
        db.commit()
    print(f"rows rewritten: {total}")


if __name__ == "__main__":
    main()
