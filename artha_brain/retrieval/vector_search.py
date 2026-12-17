"""Semantic search over chunks with the access filter applied inside SQL.

The filter is part of the same query as the vector search, so a chunk the user may not
see is never returned to Python and can never be placed in an LLM prompt.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import psycopg

ALL_PROJECTS = "*"


@dataclass(frozen=True)
class AccessScope:
    """What one user may read: project ids (or "*") and access levels."""

    projects: tuple[str, ...]
    access_levels: tuple[str, ...]

    @property
    def all_projects(self) -> bool:
        return ALL_PROJECTS in self.projects


@dataclass(frozen=True)
class SearchHit:
    chunk_id: int
    document_id: int
    document_name: str
    source_url: str | None
    project_id: str
    access_level: str
    section: str | None
    page: int | None
    content: str
    similarity: float


_SEARCH_SQL = """
SELECT c.id, c.document_id, d.name, d.source_url, c.project_id, c.access_level,
       c.section, c.page, c.content,
       1 - (c.embedding <=> %(qvec)s) AS similarity
FROM chunks c
JOIN documents d ON d.id = c.document_id
WHERE c.access_level = ANY(%(levels)s)
  AND (%(all_projects)s OR c.project_id = ANY(%(projects)s))
  AND (%(project_filter)s::text IS NULL OR c.project_id = %(project_filter)s)
ORDER BY c.embedding <=> %(qvec)s
LIMIT %(top_k)s
"""

_DENIED_SQL = """
SELECT count(*) FROM (
    SELECT c.id, c.access_level, c.project_id
    FROM chunks c
    ORDER BY c.embedding <=> %(qvec)s
    LIMIT %(top_k)s
) nearest
WHERE NOT (nearest.access_level = ANY(%(levels)s)
           AND (%(all_projects)s OR nearest.project_id = ANY(%(projects)s)))
"""


def search(
    conn: psycopg.Connection,
    query_vector: np.ndarray,
    scope: AccessScope,
    top_k: int = 6,
    min_similarity: float | None = None,
    project_id: str | None = None,
) -> list[SearchHit]:
    """Top-k chunks the scope may read, most similar first."""
    if not scope.access_levels or not scope.projects:
        return []
    params = {
        "qvec": query_vector,
        "levels": list(scope.access_levels),
        "projects": [p for p in scope.projects if p != ALL_PROJECTS],
        "all_projects": scope.all_projects,
        "project_filter": project_id,
        "top_k": top_k,
    }
    # With a WHERE filter, a plain HNSW scan can return fewer than top_k rows. Iterative scan
    # (pgvector >= 0.8) keeps scanning until enough rows pass the filter. SET LOCAL lasts
    # for the current transaction only.
    conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
    rows = conn.execute(_SEARCH_SQL, params).fetchall()
    hits = [SearchHit(*row) for row in rows]
    if min_similarity is not None:
        hits = [h for h in hits if h.similarity >= min_similarity]
    return hits


def count_denied(conn: psycopg.Connection, query_vector: np.ndarray, scope: AccessScope,
                 top_k: int = 6) -> int:
    """How many of the unfiltered top-k chunks the scope was not allowed to see (for the audit log)."""
    params = {
        "qvec": query_vector,
        "levels": list(scope.access_levels),
        "projects": [p for p in scope.projects if p != ALL_PROJECTS],
        "all_projects": scope.all_projects,
        "top_k": top_k,
    }
    return conn.execute(_DENIED_SQL, params).fetchone()[0]
