"""Indexer against a real PostgreSQL (artha-db) with a fake Drive and fake embeddings.
Skipped when the database is not reachable."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from artha_brain.config import get_settings
from artha_brain.ingestion.drive_client import DriveFile, classify
from artha_brain.ingestion.indexer import Indexer
from artha_brain.ingestion.parsers import MIME_TXT

psycopg = pytest.importorskip("psycopg")

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def drive_file(fid, name, path, modified=T0, mime=MIME_TXT):
    project, level = classify(path)
    return DriveFile(fid, name, mime, modified, f"https://drive/{fid}", path, project, level)


class FakeDrive:
    def __init__(self, files: dict):
        self.files = files            # id -> (DriveFile, bytes)
        self.downloads = 0

    def walk(self, folder_id):
        for f, _ in self.files.values():
            yield f

    def download(self, f):
        self.downloads += 1
        return self.files[f.id][1]


@pytest.fixture
def conn():
    from artha_brain.db import connect
    try:
        with connect(autocommit=True) as c:
            c.execute("DELETE FROM documents WHERE source = 'gdrive' AND source_id LIKE 'test-%'")
            yield c
            c.execute("DELETE FROM documents WHERE source = 'gdrive' AND source_id LIKE 'test-%'")
            c.execute("DELETE FROM audit_log WHERE username = 'pytest'")
    except psycopg.OperationalError:
        pytest.skip("database not reachable")


def make_drive():
    return FakeDrive({
        "test-1": (drive_file("test-1", "Architecture.txt", ("PRJ-001-jr", "internal")),
                   b"CDC uses Qlik Replicate and Kafka.\n\nContact ops@example.com for access."),
        "test-2": (drive_file("test-2", "Commercial.txt", ("PRJ-001-jr", "restricted")),
                   b"Contract value Rp 1.500.000.000 for phase one."),
        "test-3": (drive_file("test-3", "Notes.txt", ("PRJ-001-jr",)), b"Top-level notes are internal."),
        "test-4": (drive_file("test-4", "Stray.txt", ("Misc",)), b"Outside the convention."),
        "test-5": (drive_file("test-5", "Image.png", ("PRJ-001-jr", "internal"), mime="image/png"), b""),
        "test-6": (drive_file("test-6", "Secret.txt", ("PRJ-001-jr", "restricted")),
                   b"Synthetic restricted note. Kode verifikasi ZEBRA-4471."),
    })


def test_reindex_is_idempotent_and_safe(conn, fake_embedder):
    settings = get_settings().raw
    drive = make_drive()
    indexer = Indexer(conn, drive, fake_embedder, settings)

    r1 = indexer.run("folder", username="pytest")
    t = r1.totals()
    assert (t["added"], t["blocked"], t["skipped"]) == (3, 1, 2)
    status = {o.file.id: o.status for o in r1.outcomes}
    assert status["test-2"] == "blocked"            # money -> never indexed
    rows = dict(conn.execute(
        "SELECT d.source_id, d.access_level FROM documents d WHERE d.source_id LIKE 'test-%'").fetchall())
    assert rows == {"test-1": "internal", "test-3": "internal", "test-6": "restricted"}
    content = conn.execute(
        "SELECT content FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.source_id = 'test-1'"
    ).fetchone()[0]
    assert "[EMAIL]" in content and "ops@example.com" not in content

    # second run: nothing changes, nothing indexed is downloaded again
    downloads = drive.downloads
    r2 = indexer.run("folder", username="pytest")
    assert r2.changes == 0
    assert r2.count("unchanged") == 3
    assert drive.downloads - downloads == 1          # only the blocked file is re-checked

    # edit one file, move another to restricted, delete a third
    f1, _ = drive.files["test-1"]
    drive.files["test-1"] = (replace(f1, modified_at=T0 + timedelta(days=1)), b"CDC now uses Debezium.")
    f3, data3 = drive.files["test-3"]
    moved = replace(f3, path=("PRJ-001-jr", "restricted"), access_level="restricted",
                    modified_at=T0 + timedelta(days=1))
    drive.files["test-3"] = (moved, data3)
    del drive.files["test-6"]
    r3 = indexer.run("folder", username="pytest")
    t3 = r3.totals()
    assert (t3["updated"], t3["metadata_only"], t3["deleted"]) == (1, 1, 1)
    levels = dict(conn.execute(
        "SELECT DISTINCT d.source_id, c.access_level FROM chunks c JOIN documents d ON d.id = c.document_id "
        "WHERE d.source_id LIKE 'test-%'").fetchall())
    assert levels == {"test-1": "internal", "test-3": "restricted"}

    audit = conn.execute("SELECT count(*) FROM audit_log WHERE username = 'pytest' AND action = 'reindex'")
    assert audit.fetchone()[0] == 3


def test_dry_run_writes_nothing(conn, fake_embedder):
    indexer = Indexer(conn, make_drive(), fake_embedder, get_settings().raw)
    report = indexer.run("folder", dry_run=True, username="pytest")
    assert report.count("added") == 3
    n = conn.execute("SELECT count(*) FROM documents WHERE source_id LIKE 'test-%'").fetchone()[0]
    assert n == 0
