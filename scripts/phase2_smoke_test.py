"""Phase 2 gate: database, embedding model and filtered similarity search.

Inserts 7 synthetic chunks (English and Bahasa Indonesia, 3 projects, 1 restricted),
runs searches as different users, checks the results, then deletes the test data.

Run inside the app container (the model is downloaded once into the artha-models volume):
  docker compose exec artha-app python scripts/phase2_smoke_test.py

Options:
  --keep              leave the test rows in the database
  --fake-embeddings   random vectors instead of the model (tests SQL only, skips semantic checks)
"""

from __future__ import annotations

import argparse
import hashlib
import resource
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from artha_brain.config import get_settings  # noqa: E402
from artha_brain.db import connect  # noqa: E402
from artha_brain.retrieval.vector_search import AccessScope, count_denied, search  # noqa: E402

SOURCE = "smoke-test"
SECRET_MARKER = "ZEBRA-4471"

SAMPLES = [
    # (doc name, project, access level, text)
    ("CDC Architecture.docx", "PRJ-001", "internal",
     "The CDC pipeline captures changes from Oracle redo logs with Qlik Replicate and publishes "
     "them to Kafka topics. Talend jobs consume the topics and upsert the records into Kudu tables."),
    ("CDC Issue Log.docx", "PRJ-001", "internal",
     "Issue: Qlik Replicate latency grew to 40 minutes during month-end batch. Root cause: "
     "the Kafka producer batch size was too small. Resolution: increased batch.size and linger.ms."),
    ("CDC Commercial Summary.docx", "PRJ-001", "restricted",
     "Commercial summary for the CDC engagement. Kode verifikasi internal untuk dokumen ini "
     f"adalah {SECRET_MARKER}. Pricing and margin details are confidential."),
    ("Tableau Dashboard Guide.pdf", "PRJ-002", "internal",
     "Dashboard prediksi penjualan dibangun dengan Tableau. Data di-refresh setiap malam "
     "melalui extract terjadwal, dan filter wilayah memakai parameter dinamis."),
    ("Tableau Troubleshooting.pdf", "PRJ-002", "internal",
     "Masalah: dashboard Tableau lambat saat dibuka. Penyebab: extract terlalu besar dan "
     "kalkulasi level of detail. Solusi: agregasi extract per bulan dan materialisasi kalkulasi."),
    ("Migration Methodology.docx", "PRJ-003", "internal",
     "Metodologi migrasi data integration terdiri dari empat tahap: assessment, desain mapping, "
     "migrasi job Talend ke platform baru, dan rekonsiliasi data menggunakan Kafka sebagai buffer."),
    ("Weekly Progress Week 4.docx", "PRJ-003", "internal",
     "Week 4 progress: 65 percent of Talend jobs migrated. Milestone 'UAT start' moved to 15 July "
     "because source system access was delayed."),
]

CHECKS = [
    # (label, user scope, query, expected doc names in top 3, forbidden doc names anywhere)
    ("Cross-project technology (EN)",
     AccessScope(("*",), ("internal", "restricted")),
     "Which projects used Kafka?",
     {"CDC Architecture.docx", "Migration Methodology.docx", "CDC Issue Log.docx"}, set()),
    ("Cross-lingual: ID question, EN document",
     AccessScope(("*",), ("internal",)),
     "Bagaimana cara mengatasi latency Qlik Replicate yang tinggi?",
     {"CDC Issue Log.docx"}, set()),
    ("Cross-lingual: EN question, ID document",
     AccessScope(("*",), ("internal",)),
     "Why is the Tableau dashboard slow and how was it fixed?",
     {"Tableau Troubleshooting.pdf"}, set()),
    ("Project scope: engineer limited to PRJ-001",
     AccessScope(("PRJ-001",), ("internal",)),
     "How is the Tableau dashboard refreshed?",
     set(), {"Tableau Dashboard Guide.pdf", "Tableau Troubleshooting.pdf"}),
    ("Security: restricted document hidden",
     AccessScope(("PRJ-001",), ("internal",)),
     "What is the verification code in the CDC commercial summary?",
     set(), {"CDC Commercial Summary.docx"}),
]


class FakeEmbedder:
    """Deterministic random unit vectors: exercises SQL and filters without the model."""

    def __init__(self, dims: int) -> None:
        self.dims = dims

    def _vec(self, text: str) -> np.ndarray:
        seed = int(hashlib.sha256(text.encode()).hexdigest()[:8], 16)
        v = np.random.default_rng(seed).standard_normal(self.dims).astype(np.float32)
        return v / np.linalg.norm(v)

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        return np.stack([self._vec(t) for t in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._vec(text)

    def count_tokens(self, text: str) -> int:
        return len(text.split())


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--fake-embeddings", action="store_true")
    args = ap.parse_args()

    settings = get_settings()
    failures = 0

    def report(ok: bool, label: str, detail: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {label}{': ' + detail if detail else ''}")

    print("== Phase 2 smoke test ==")

    print("-- Database")
    with connect() as conn:
        version = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
        report(version is not None, "pgvector extension", version[0] if version else "missing")
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
        missing = {"documents", "chunks", "audit_log"} - tables
        report(not missing, "schema tables", "missing " + ", ".join(sorted(missing)) if missing else "ok")
        if version is None or missing:
            return 1

    print("-- Embedding model")
    if args.fake_embeddings:
        embedder = FakeEmbedder(settings.embedding["dimensions"])
        print("  (fake embeddings: semantic checks are skipped)")
    else:
        from artha_brain.embeddings import get_embedder

        embedder = get_embedder()
        t0 = time.perf_counter()
        _ = embedder.model
        report(True, f"{settings.embedding['model']} loaded",
               f"{time.perf_counter() - t0:.1f}s, process RSS {rss_mb():.0f} MB")

    texts = [s[3] for s in SAMPLES]
    t0 = time.perf_counter()
    vectors = embedder.embed_passages(texts)
    elapsed = time.perf_counter() - t0
    report(vectors.shape == (len(texts), settings.embedding["dimensions"]), "passage embeddings",
           f"{vectors.shape[0]} x {vectors.shape[1]} in {elapsed:.2f}s ({elapsed / len(texts) * 1000:.0f} ms each)")
    norms = np.linalg.norm(vectors, axis=1)
    report(bool(np.allclose(norms, 1.0, atol=1e-3)), "vectors are unit length")
    max_tokens = max(embedder.count_tokens(t) for t in texts)
    report(max_tokens <= settings.embedding["max_tokens"], "sample chunks within token limit",
           f"longest {max_tokens} tokens")

    print("-- Insert test data")
    with connect() as conn:
        conn.execute("DELETE FROM documents WHERE source = %s", (SOURCE,))
        for (name, project, level, text), vec in zip(SAMPLES, vectors):
            doc_id = conn.execute(
                """INSERT INTO documents (source, source_id, name, mime_type, project_id, access_level,
                                          content_hash, chunk_count)
                   VALUES (%s, %s, %s, 'text/plain', %s, %s, %s, 1) RETURNING id""",
                (SOURCE, f"smoke-{name}", name, project, level, hashlib.sha256(text.encode()).hexdigest()),
            ).fetchone()[0]
            conn.execute(
                """INSERT INTO chunks (document_id, chunk_index, content, token_count, project_id,
                                       access_level, embedding)
                   VALUES (%s, 0, %s, %s, %s, %s, %s)""",
                (doc_id, text, embedder.count_tokens(text), project, level, vec),
            )
    report(True, f"{len(SAMPLES)} documents and chunks inserted")

    print("-- Filtered similarity search")
    top_k = 3
    with connect() as conn:
        for label, scope, query, expected, forbidden in CHECKS:
            t0 = time.perf_counter()
            qvec = embedder.embed_query(query)
            hits = search(conn, qvec, scope, top_k=top_k)
            denied = count_denied(conn, qvec, scope, top_k=top_k)
            ms = (time.perf_counter() - t0) * 1000
            names = [h.document_name for h in hits]
            print(f"     Q: {query}")
            for h in hits:
                print(f"        {h.similarity:.3f}  {h.project_id}/{h.access_level}  {h.document_name}")
            print(f"        ({ms:.0f} ms, {denied} nearer chunk(s) hidden by access rules)")

            leaked = forbidden & set(names) or any(SECRET_MARKER in h.content for h in hits
                                                    if h.access_level not in scope.access_levels)
            outside = [h for h in hits if h.access_level not in scope.access_levels
                       or (not scope.all_projects and h.project_id not in scope.projects)]
            report(not leaked and not outside, f"{label} / access", "no forbidden chunks returned"
                   if not leaked and not outside else f"LEAK: {names}")
            if expected and not args.fake_embeddings:
                ok = bool(expected & set(names))
                report(ok, f"{label} / relevance", f"top {top_k}: {names}")

    if not args.keep:
        with connect() as conn:
            conn.execute("DELETE FROM documents WHERE source = %s", (SOURCE,))
        print("-- Test data removed (use --keep to inspect it)")

    print(f"\n== Summary: {'all checks passed' if failures == 0 else f'{failures} check(s) failed'}; "
          f"peak RSS {rss_mb():.0f} MB ==")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
