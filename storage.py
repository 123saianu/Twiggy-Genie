"""One SQL dialect for the demo's SQLite and Postgres stores."""

import sqlite3
from contextlib import contextmanager

import psycopg


class Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)


def factory(cur):
    names = [c.name for c in cur.description or ()]
    return lambda values: Row(zip(names, values))


class Postgres:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql.replace("?", "%s"), params)

    def executescript(self, sql):
        self.conn.execute(
            sql.replace(
                "id INTEGER PRIMARY KEY,email", "id SERIAL PRIMARY KEY,email"
            ).replace(" REAL", " DOUBLE PRECISION")
        )


@contextmanager
def connect(url):
    if url.startswith(("postgresql://", "postgres://")):
        with psycopg.connect(url, row_factory=factory, connect_timeout=8) as conn:
            # Serialize short transactions like SQLite BEGIN IMMEDIATE.
            conn.execute("SET LOCAL lock_timeout = '8s'")
            conn.execute("SELECT pg_advisory_xact_lock(8226519)")
            yield Postgres(conn)
        return
    db = sqlite3.connect(url, timeout=8)
    db.row_factory = sqlite3.Row
    try:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate")
        yield db
        db.commit()
    finally:
        db.close()
