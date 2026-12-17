"""PostgreSQL connection helper with pgvector support."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from pgvector.psycopg import register_vector

from artha_brain.config import get_settings


@contextmanager
def connect(autocommit: bool = False) -> Iterator[psycopg.Connection]:
    """Open a connection with the pgvector type registered.

    Without autocommit, the block runs in one transaction: committed on success,
    rolled back on any exception.
    """
    conn = psycopg.connect(get_settings().pg_dsn, autocommit=autocommit)
    try:
        register_vector(conn)
        yield conn
        if not autocommit:
            conn.commit()
    except Exception:
        if not autocommit:
            conn.rollback()
        raise
    finally:
        conn.close()
