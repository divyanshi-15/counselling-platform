"""Move every encrypted column to the first key in CLINICAL_KEYS: `python -m backend.scripts.reencrypt`.
Run it after adding a key. Remove the old key from CLINICAL_KEYS only when this reports 0 rows on a second run."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from backend.app import crypto
from backend.app.db import Base, SessionLocal


def encrypted_columns() -> list[tuple[str, str, str, tuple[str, ...]]]:
    import backend.app.models  # noqa: F401  (registers the tables)

    return [(t.name, c.name, "json" if isinstance(c.type, crypto.EncryptedJSON) else "text", getattr(c.type, "clear", ()))
            for t in Base.metadata.sorted_tables for c in t.columns if isinstance(c.type, (crypto.EncryptedText, crypto.EncryptedJSON))]


def files() -> int:
    """Files sent in messages and licence documents are sealed on disk. Documents from before that are sealed here too.
    Each is replaced in one step, so stopping halfway loses nothing."""
    from backend.app import messages, verification
    from backend.app.models import VerificationDocument

    with SessionLocal() as db:
        plain = {d.storage_key for d in db.scalars(select(VerificationDocument)) if (p := verification.upload_dir() / d.storage_key).is_file() and p.stat().st_size == d.size}
    return _reseal(messages.file_dir(), messages.FILE_PURPOSE, set()) + _reseal(verification.upload_dir(), verification.FILE_PURPOSE, plain)


def _reseal(folder: Path, purpose: str, plain: set[str]) -> int:
    current, done = f"{next(iter(crypto._keys()))}:".encode(), 0
    for path in sorted(p for p in folder.glob("*") if p.is_file()) if folder.is_dir() else []:
        blob = path.read_bytes()
        if path.suffix or (path.name not in plain and blob.startswith(current)):
            continue
        fresh = path.with_suffix(".new")
        fresh.write_bytes(crypto.encrypt_bytes(blob if path.name in plain else crypto.decrypt_bytes(blob, purpose), purpose))
        fresh.replace(path)
        done += 1
    return done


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
    sealed = files()
    print(f"files: {sealed}")
    total += sealed
    print(f"rows rewritten: {total}")


if __name__ == "__main__":
    main()
