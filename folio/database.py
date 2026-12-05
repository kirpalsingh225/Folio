"""Small DB-API bridge: parameterized SQL, bounded PostgreSQL pool and transactions."""

import re
import sqlite3
from contextlib import contextmanager

from psycopg import IntegrityError as PostgresIntegrityError, sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

INTEGRITY_ERRORS = (sqlite3.IntegrityError, PostgresIntegrityError)


def postgres_sql(sql):
    # Preserve quoted strings/identifiers. Parameter values never become SQL text.
    return re.sub(
        r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\?", lambda m: "%s" if m[0] == "?" else m[0], sql.replace("%", "%%")
    )


class Connection:
    def __init__(self, raw, postgres=False):
        self.raw, self.postgres = raw, postgres

    def execute(self, sql, values=()):
        if self.postgres:
            return self.raw.execute(postgres_sql(sql), values)
        return self.raw.execute(sql, values)

    def executescript(self, script):
        if self.postgres:
            raise RuntimeError("Apply PostgreSQL schema migrations separately; runtime credentials cannot run DDL.")
        return self.raw.executescript(script)

    def begin_write(self):
        if self.postgres:
            # Preserve SQLite's serialized critical sections across backend connections.
            self.raw.execute("SELECT pg_advisory_xact_lock(718221905)")
        else:
            self.raw.execute("BEGIN IMMEDIATE")


class PostgresDatabase:
    def __init__(self, url, schema="folio"):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", schema):
            raise ValueError("Invalid database schema")
        self.schema = schema
        self.pool = ConnectionPool(
            url,
            min_size=0,
            max_size=4,
            timeout=15,
            kwargs={"row_factory": dict_row, "prepare_threshold": None, "connect_timeout": 10, "sslmode": "require"},
            open=True,
        )

    @contextmanager
    def connection(self):
        with self.pool.connection() as raw:
            with raw.transaction():
                raw.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(sql.Identifier(self.schema)))
                raw.execute("SET LOCAL statement_timeout = '15s'")
                # Supabase/pooler defaults may round text-form floating-point results.
                raw.execute("SET LOCAL extra_float_digits = 3")
                yield Connection(raw, postgres=True)

    def close(self):
        self.pool.close()
