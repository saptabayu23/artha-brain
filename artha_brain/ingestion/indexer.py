"""Manual, idempotent re-indexing of the Drive pilot folder.

For every file in the folder:
  unchanged      same Drive modifiedTime, project and access level -> nothing is downloaded
  metadata_only  content hash unchanged (e.g. renamed or moved) -> metadata updated, no re-embedding
  added/updated  downloaded, parsed, scanned, chunked, embedded; old chunks replaced in one transaction
  blocked        the sensitive-data scan found a "block" category -> not indexed (and removed if it was)
  skipped        unsupported type or outside the folder convention -> not indexed (and removed if it was)
Documents in the index that are no longer in the folder are deleted.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from artha_brain.config import ROOT
from artha_brain.ingestion.chunker import chunk_sections
from artha_brain.ingestion.drive_client import DriveFile
from artha_brain.ingestion.parsers import Section, UnsupportedDocument, parse
from artha_brain.ingestion.sensitive_scan import scan

SOURCE = "gdrive"


@dataclass
class FileOutcome:
    status: str
    file: DriveFile
    detail: str = ""
    chunks: int = 0
    findings: list[str] = field(default_factory=list)


@dataclass
class ReindexReport:
    outcomes: list[FileOutcome] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def count(self, status: str) -> int:
        return sum(1 for o in self.outcomes if o.status == status)

    def totals(self) -> dict[str, int]:
        statuses = ("added", "updated", "metadata_only", "unchanged", "blocked", "skipped", "error")
        out = {s: self.count(s) for s in statuses}
        out["deleted"] = len(self.deleted)
        out["chunks_written"] = sum(o.chunks for o in self.outcomes if o.status in ("added", "updated"))
        return out

    @property
    def changes(self) -> int:
        t = self.totals()
        return t["added"] + t["updated"] + t["metadata_only"] + t["deleted"]


def load_allowlist(path: Path = ROOT / "config" / "scan_allowlist.yaml") -> set[str]:
    """Drive file ids a person reviewed and allowed despite "block" findings."""
    if not path.exists():
        return set()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(entry["file_id"]) for entry in data.get("allow", []) if entry.get("file_id")}


def embedding_text(name: str, heading: str | None, text: str) -> str:
    """What gets embedded: the chunk plus its document name and heading, which helps
    questions that name a document or topic. The stored chunk content stays unchanged."""
    header = f"Document: {name}"
    if heading:
        header += f"\nSection: {heading}"
    return f"{header}\n\n{text}"


class Indexer:
    def __init__(self, conn, drive, embedder, settings: dict[str, Any]) -> None:
        self.conn = conn
        self.drive = drive
        self.embedder = embedder
        self.settings = settings
        self.supported = set(settings["ingestion"]["supported_mime_types"])
        self.policy = settings.get("sensitive_scan", {}).get("policy", {})
        self.allowlist = load_allowlist()

    # ---------------------------------------------------------------- helpers
    def _existing(self, project: str | None) -> dict[str, dict]:
        rows = self.conn.execute(
            """SELECT id, source_id, name, project_id, access_level, modified_at, content_hash
               FROM documents WHERE source = %s AND (%s::text IS NULL OR project_id = %s)""",
            (SOURCE, project, project),
        ).fetchall()
        keys = ("id", "source_id", "name", "project_id", "access_level", "modified_at", "content_hash")
        return {r[1]: dict(zip(keys, r)) for r in rows}

    def _delete(self, source_id: str) -> None:
        self.conn.execute("DELETE FROM documents WHERE source = %s AND source_id = %s", (SOURCE, source_id))

    def _extract(self, f: DriveFile) -> tuple[list[Section], list[str], bool, str]:
        """Download, parse and scan. Returns (redacted sections, finding lines, blocked, content hash)."""
        sections = parse(self.drive.download(f), f.mime_type)
        raw = "\n\n".join(s.text for s in sections)
        content_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        findings: list[str] = []
        blocked = False
        redacted: list[Section] = []
        for s in sections:
            result = scan(s.text, self.policy)
            blocked |= result.blocked
            where = f"p.{s.page}" if s.page else (s.heading or "-")
            findings += [f"{x.action}:{x.category} [{where}] {x.context}" for x in result.findings]
            redacted.append(Section(text=result.text, heading=s.heading, page=s.page))
        return redacted, findings, blocked, content_hash

    def _write(self, f: DriveFile, sections: list[Section], content_hash: str) -> int:
        chunking = self.settings["chunking"]
        chunks = chunk_sections(
            sections, self.embedder.count_tokens,
            target_tokens=chunking["target_tokens"], overlap_tokens=chunking["overlap_tokens"],
        )
        vectors = self.embedder.embed_passages([embedding_text(f.name, c.heading, c.text) for c in chunks]) \
            if chunks else []
        with self.conn.transaction():
            self._delete(f.id)
            doc_id = self.conn.execute(
                """INSERT INTO documents (source, source_id, name, mime_type, project_id, access_level,
                                          source_url, modified_at, content_hash, chunk_count)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                (SOURCE, f.id, f.name, f.mime_type, f.project_id, f.access_level, f.web_url,
                 f.modified_at, content_hash, len(chunks)),
            ).fetchone()[0]
            with self.conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO chunks (document_id, chunk_index, content, section, page, token_count,
                                           project_id, access_level, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [(doc_id, i, c.text, c.heading, c.page, c.token_count, f.project_id, f.access_level, v)
                     for i, (c, v) in enumerate(zip(chunks, vectors))],
                )
        return len(chunks)

    def _update_metadata(self, f: DriveFile, doc_id: int) -> None:
        with self.conn.transaction():
            self.conn.execute(
                """UPDATE documents SET name = %s, project_id = %s, access_level = %s, source_url = %s,
                          modified_at = %s, indexed_at = now() WHERE id = %s""",
                (f.name, f.project_id, f.access_level, f.web_url, f.modified_at, doc_id),
            )
            self.conn.execute(
                "UPDATE chunks SET project_id = %s, access_level = %s WHERE document_id = %s",
                (f.project_id, f.access_level, doc_id),
            )

    # ---------------------------------------------------------------- main
    def run(self, folder_id: str, *, project: str | None = None, dry_run: bool = False,
            force: bool = False, username: str = "cli") -> ReindexReport:
        started = time.perf_counter()
        report = ReindexReport()
        existing = self._existing(project)
        keep: set[str] = set()

        for f in self.drive.walk(folder_id):
            if project and f.project_id != project:
                continue
            prev = existing.get(f.id)

            reason = None
            if f.mime_type not in self.supported:
                reason = f"unsupported type {f.mime_type}"
            elif f.project_id is None:
                reason = "not under a PRJ-xxx project folder"
            elif f.access_level is None:
                reason = f"subfolder '{f.path[1]}' is not internal/ or restricted/"
            if reason:
                report.outcomes.append(FileOutcome("skipped", f, reason))
                continue

            if prev and not force and prev["modified_at"] == f.modified_at \
                    and (prev["name"], prev["project_id"], prev["access_level"]) == \
                        (f.name, f.project_id, f.access_level):
                keep.add(f.id)
                report.outcomes.append(FileOutcome("unchanged", f))
                continue

            try:
                sections, findings, blocked, content_hash = self._extract(f)
            except UnsupportedDocument as exc:
                report.outcomes.append(FileOutcome("skipped", f, str(exc)))
                continue
            except Exception as exc:  # noqa: BLE001 - one bad file must not stop the run
                if prev:
                    keep.add(f.id)   # keep the last good version
                report.outcomes.append(FileOutcome("error", f, f"{type(exc).__name__}: {exc}"))
                continue

            if blocked and f.id not in self.allowlist:
                report.outcomes.append(FileOutcome("blocked", f, "sensitive data found", findings=findings))
                continue

            if prev and not force and prev["content_hash"] == content_hash:
                keep.add(f.id)
                if not dry_run:
                    self._update_metadata(f, prev["id"])
                report.outcomes.append(FileOutcome("metadata_only", f, findings=findings))
                continue

            status = "updated" if prev else "added"
            n = 0 if dry_run else self._write(f, sections, content_hash)
            keep.add(f.id)
            report.outcomes.append(FileOutcome(status, f, chunks=n, findings=findings))

        for source_id, prev in existing.items():
            if source_id not in keep:
                report.deleted.append(prev["name"])
                if not dry_run:
                    with self.conn.transaction():
                        self._delete(source_id)

        report.seconds = time.perf_counter() - started
        if not dry_run:
            with self.conn.transaction():
                self.conn.execute(
                    """INSERT INTO audit_log (username, action, latency_ms, status, detail)
                       VALUES (%s, 'reindex', %s, %s, %s)""",
                    (username, int(report.seconds * 1000),
                     "ok" if report.count("error") == 0 else "partial",
                     json.dumps({"project": project, "force": force, **report.totals()})),
                )
        return report
