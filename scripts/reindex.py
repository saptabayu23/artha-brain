"""Manual re-index of the Google Drive pilot folder (Phase 3).

Run inside the app container:
  docker compose exec artha-app python scripts/reindex.py --dry-run     # show what would change
  docker compose exec artha-app python scripts/reindex.py               # apply
  docker compose exec artha-app python scripts/reindex.py --project PRJ-001
  docker compose exec artha-app python scripts/reindex.py --force       # re-embed everything

Exit code 0 = no errors, 1 = some files failed (see the report).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from artha_brain.config import get_settings  # noqa: E402
from artha_brain.db import connect  # noqa: E402
from artha_brain.embeddings import get_embedder  # noqa: E402
from artha_brain.google_auth import get_credentials  # noqa: E402
from artha_brain.ingestion.drive_client import DriveClient  # noqa: E402
from artha_brain.ingestion.indexer import Indexer, ReindexReport  # noqa: E402


def print_report(report: ReindexReport, dry_run: bool) -> None:
    order = ("added", "updated", "metadata_only", "blocked", "skipped", "error", "unchanged")
    for status in order:
        items = [o for o in report.outcomes if o.status == status]
        if not items:
            continue
        print(f"\n-- {status} ({len(items)})")
        for o in items:
            where = "/".join(o.file.path + (o.file.name,))
            extra = f" [{o.chunks} chunks]" if o.chunks else ""
            extra += f" - {o.detail}" if o.detail else ""
            print(f"  {where}{extra}")
            shown = o.findings if status == "blocked" else [x for x in o.findings if x.startswith("redact")]
            for line in shown[:10]:
                print(f"      {line}")
            if len(shown) > 10:
                print(f"      ... {len(shown) - 10} more")
    if report.deleted:
        print(f"\n-- deleted from index ({len(report.deleted)})")
        for name in report.deleted:
            print(f"  {name}")
    t = report.totals()
    label = "DRY RUN, nothing written" if dry_run else "applied"
    print(f"\n== {label}: {t['added']} added, {t['updated']} updated, {t['metadata_only']} metadata only, "
          f"{t['unchanged']} unchanged, {t['deleted']} deleted, {t['blocked']} blocked, "
          f"{t['skipped']} skipped, {t['error']} errors; {t['chunks_written']} chunks in "
          f"{report.seconds:.1f}s ==")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    ap.add_argument("--project", help="limit to one project id, e.g. PRJ-001")
    ap.add_argument("--force", action="store_true", help="re-download and re-embed every file")
    ap.add_argument("--user", default="cli", help="name recorded in audit_log")
    args = ap.parse_args()

    settings = get_settings()
    if not settings.drive_folder_id:
        sys.exit("DRIVE_FOLDER_ID is empty in .env")

    drive = DriveClient(get_credentials())
    with connect(autocommit=True) as conn:
        indexer = Indexer(conn, drive, get_embedder(), settings.raw)
        report = indexer.run(settings.drive_folder_id, project=args.project, dry_run=args.dry_run,
                             force=args.force, username=args.user)
    print_report(report, args.dry_run)
    return 1 if report.count("error") else 0


if __name__ == "__main__":
    sys.exit(main())
