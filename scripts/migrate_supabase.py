"""Snapshot/export and validate a SQLite -> PostgreSQL transfer without printing records.

    python -m scripts.migrate_supabase --snapshot
    python -m scripts.migrate_supabase --verify .data/migration/portfolio.db

Export SQL is sensitive and stays in ignored .data. Never commit it.
"""

import argparse
import hashlib
import json
import sqlite3
from pathlib import Path

from folio.settings import get_settings
from folio.store import Store


def identifier(value):
    return '"' + value.replace('"', '""') + '"'


def rows_digest(rows):
    encoded = sorted(json.dumps(dict(row), ensure_ascii=False, sort_keys=True, separators=(",", ":")) for row in rows)
    return hashlib.sha256("\n".join(encoded).encode()).hexdigest()


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, (float, int)):
        return repr(value)
    # Hex decoding avoids quotes, backslashes, dollar delimiters and SQL injection.
    return "convert_from(decode('" + str(value).encode().hex() + "','hex'),'UTF8')"


def inventory(connection):
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    result = {}
    for table in tables:
        rows = connection.execute("SELECT * FROM " + identifier(table)).fetchall()
        result[table] = {"count": len(rows), "sha256": rows_digest(rows)}
    return result


def export(source, directory):
    directory.mkdir(parents=True, exist_ok=False)
    snapshot = directory / "portfolio.db"
    with sqlite3.connect(source) as live, sqlite3.connect(snapshot) as backup:
        live.backup(backup)
    connection = sqlite3.connect(snapshot)
    connection.row_factory = sqlite3.Row
    statements = ["BEGIN; SET LOCAL search_path TO folio,pg_catalog;"]
    manifest = inventory(connection)
    # Refuse to merge a second copy into a destination containing application data.
    for table in manifest:
        statements.append(
            f"DO $$ BEGIN IF EXISTS(SELECT 1 FROM folio.{identifier(table)}) THEN RAISE EXCEPTION 'Destination is not empty'; END IF; END $$;"
        )
    for table in manifest:
        rows = connection.execute("SELECT * FROM " + identifier(table)).fetchall()
        if not rows:
            continue
        columns = ",".join(identifier(key) for key in rows[0].keys())
        for row in rows:
            values = ",".join(literal(value) for value in row)
            statements.append(f"INSERT INTO folio.{identifier(table)}({columns}) VALUES({values});")
    for table in ("messages", "context_metrics"):
        statements.append(
            f"SELECT setval(pg_get_serial_sequence('folio.{table}','id'),COALESCE(MAX(id),1),MAX(id) IS NOT NULL) FROM folio.{table};"
        )
    statements.append("COMMIT;")
    sql = "\n".join(statements)
    if len(sql.encode()) > 1_800_000:
        raise RuntimeError(
            "Export exceeds connector transfer limit; use a direct PostgreSQL client for streaming import."
        )
    (directory / "import.sql").write_text(sql, encoding="utf-8")
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    connection.close()
    return {"snapshot": str(snapshot), "tables": len(manifest), "rows": sum(r["count"] for r in manifest.values())}


def verify(snapshot, store):
    connection = sqlite3.connect(snapshot)
    connection.row_factory = sqlite3.Row
    expected = inventory(connection)
    mismatches = []
    for table, original in expected.items():
        rows = store.all("SELECT * FROM " + identifier(table))
        if len(rows) != original["count"] or rows_digest(rows) != original["sha256"]:
            mismatches.append(table)
    connection.close()
    if mismatches:
        raise RuntimeError("Migration verification failed for tables: " + ", ".join(mismatches))
    # Validate the original encryption key without printing decrypted credentials.
    for row in store.all("SELECT user_id,provider FROM connections"):
        store.secret(row["user_id"], row["provider"])
    return {"verified": True, "tables": len(expected), "rows": sum(r["count"] for r in expected.values())}


def import_snapshot(snapshot, store):
    """Atomically load an empty destination. Sequence reset is a separate admin step."""
    if not store.postgres:
        raise ValueError("Destination must be PostgreSQL")
    connection = sqlite3.connect(snapshot)
    connection.row_factory = sqlite3.Row
    try:
        manifest = inventory(connection)
        with store.db() as db:
            db.begin_write()
            for table in manifest:
                if db.execute("SELECT 1 FROM " + identifier(table) + " LIMIT 1").fetchone():
                    raise RuntimeError("Destination is not empty; import aborted without changes.")
            for table in manifest:
                rows = connection.execute("SELECT * FROM " + identifier(table)).fetchall()
                for row in rows:
                    columns = ",".join(identifier(key) for key in row.keys())
                    placeholders = ",".join("?" for _ in row)
                    db.execute(f"INSERT INTO {identifier(table)}({columns}) VALUES({placeholders})", tuple(row))
                copied = db.execute("SELECT * FROM " + identifier(table)).fetchall()
                if rows_digest(copied) != manifest[table]["sha256"]:
                    raise RuntimeError("Imported contents differ for " + table + "; transaction rolled back.")
        return {"imported": True, "tables": len(manifest), "rows": sum(r["count"] for r in manifest.values())}
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--directory", type=Path, default=Path(".data/migration"))
    args = parser.parse_args()
    settings = get_settings()
    if args.snapshot:
        print(json.dumps(export(settings.database_path, args.directory)))
    elif args.verify:
        if not settings.supabase_database_url.get_secret_value():
            parser.error("Set SUPABASE_DATABASE_URL before verifying")
        store = Store(
            settings.database_path,
            settings.supabase_database_url.get_secret_value(),
            settings.encryption_key.get_secret_value(),
        )
        try:
            print(json.dumps(verify(args.verify, store)))
        finally:
            store.close()
    else:
        parser.error("Choose --snapshot or --verify")


if __name__ == "__main__":
    main()
