"""Artha Centralized Brain - Phase 1 Google Cloud and Workspace check.

Read-only. Verifies that the application credentials can:
  1. call Gemini through Vertex AI,
  2. list the pilot folder in Google Drive,
  3. read the header row of the project registry in Google Sheets.

Usage:
  pip install -r scripts/requirements-check.txt
  python scripts/check_gcp.py
  python scripts/check_gcp.py --probe-locations global,asia-southeast1,asia-southeast2
  python scripts/check_gcp.py --skip drive,sheets
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
SCOPES = [
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
]
FOLDER_MIME = "application/vnd.google-apps.folder"
PROJECT_FOLDER_RE = re.compile(r"^(PRJ-\d{3})(-[A-Za-z0-9-]+)?$")

results: list[tuple[str, str, str]] = []


def record(status: str, name: str, detail: str) -> None:
    results.append((status, name, detail))
    print(f"  [{status}] {name}: {detail}")


def load_credentials():
    """Service account key if GOOGLE_APPLICATION_CREDENTIALS is set, else ADC (e.g. on a GCP VM)."""
    import google.auth
    from google.oauth2 import service_account

    key_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if key_path:
        path = (ROOT / key_path).resolve() if not Path(key_path).is_absolute() else Path(key_path)
        if not path.exists():
            sys.exit(f"Key file not found: {path}. Fix GOOGLE_APPLICATION_CREDENTIALS in .env.")
        if os.name != "nt" and path.stat().st_mode & 0o077:
            print(f"  [WARN] {path} is readable by other users. Run: chmod 600 {path}")
        creds = service_account.Credentials.from_service_account_file(str(path), scopes=SCOPES)
        print(f"  Using service account: {creds.service_account_email}")
        return creds
    # An empty GOOGLE_APPLICATION_CREDENTIALS (as on the GCP VM) must not reach google.auth.
    os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    creds, _ = google.auth.default(scopes=SCOPES)
    print(f"  Using Application Default Credentials ({type(creds).__name__})")
    return creds


def check_gemini(creds, project: str, location: str, model: str) -> None:
    from google import genai

    name = f"Gemini {model} @ {location}"
    try:
        client = genai.Client(vertexai=True, project=project, location=location, credentials=creds)
        start = time.perf_counter()
        resp = client.models.generate_content(
            model=model,
            contents="Reply with exactly: ARTHA OK",
        )
        elapsed = time.perf_counter() - start
        usage = resp.usage_metadata
        record(
            "PASS",
            name,
            f"'{(resp.text or '').strip()}' in {elapsed:.1f}s "
            f"(input {usage.prompt_token_count} / output {usage.candidates_token_count} tokens)",
        )
    except Exception as exc:  # noqa: BLE001 - report any API error clearly
        record("FAIL", name, f"{type(exc).__name__}: {str(exc)[:300]}")


def walk_drive(service, folder_id: str, path: str = ""):
    page_token = None
    while True:
        resp = (
            service.files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false",
                fields="nextPageToken, files(id, name, mimeType, modifiedTime)",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                pageSize=200,
                pageToken=page_token,
            )
            .execute()
        )
        for f in resp.get("files", []):
            child_path = f"{path}/{f['name']}"
            if f["mimeType"] == FOLDER_MIME:
                yield from walk_drive(service, f["id"], child_path)
            else:
                yield child_path, f
        page_token = resp.get("nextPageToken")
        if not page_token:
            break


def check_drive(creds, folder_id: str, settings: dict) -> None:
    from googleapiclient.discovery import build

    if not folder_id:
        record("SKIP", "Drive", "DRIVE_FOLDER_ID is empty in .env")
        return
    try:
        service = build("drive", "v3", credentials=creds, cache_discovery=False)
        files = list(walk_drive(service, folder_id))
    except Exception as exc:  # noqa: BLE001
        record("FAIL", "Drive", f"{type(exc).__name__}: {str(exc)[:300]} "
               "(is the folder shared with the service account as Viewer?)")
        return

    supported = set(settings["ingestion"]["supported_mime_types"])
    levels = set(settings["ingestion"]["access_levels"])
    n_supported = 0
    for path, f in files:
        parts = [p for p in path.split("/") if p]
        project = PROJECT_FOLDER_RE.match(parts[0]).group(1) if parts and PROJECT_FOLDER_RE.match(parts[0]) else None
        level = parts[1] if len(parts) > 2 and parts[1] in levels else None
        ok_type = f["mimeType"] in supported
        n_supported += ok_type
        notes = []
        if not ok_type:
            notes.append("unsupported type")
        if not project:
            notes.append("not under a PRJ-xxx folder")
        if len(parts) > 2 and not level:
            notes.append(f"subfolder '{parts[1]}' is not an access level")
        flag = "!!" if notes else "  "
        print(f"     {flag} {path}  [{project or '-'} / {level or 'internal'}] {'; '.join(notes)}")
    status = "PASS" if files else "WARN"
    record(status, "Drive", f"{len(files)} files found, {n_supported} of a supported type")


def check_sheets(creds, sheet_id: str, tab: str, settings: dict) -> None:
    from googleapiclient.discovery import build

    if not sheet_id:
        record("SKIP", "Sheets", "REGISTRY_SHEET_ID is empty in .env")
        return
    try:
        service = build("sheets", "v4", credentials=creds, cache_discovery=False)
        resp = service.spreadsheets().values().get(spreadsheetId=sheet_id, range=f"'{tab}'!A1:Z").execute()
    except Exception as exc:  # noqa: BLE001
        record("FAIL", "Sheets", f"{type(exc).__name__}: {str(exc)[:300]} "
               "(is the sheet shared with the service account, and does the tab name match?)")
        return
    rows = resp.get("values", [])
    header = [c.strip() for c in rows[0]] if rows else []
    expected = settings["registry"]["expected_columns"]
    missing = [c for c in expected if c not in header]
    extra = [c for c in header if c not in expected]
    if missing:
        record("FAIL", "Sheets", f"missing columns: {', '.join(missing)}")
    else:
        record("PASS", "Sheets", f"all {len(expected)} columns present, {max(len(rows) - 1, 0)} project rows")
    if extra:
        print(f"     note: extra columns ignored by the app: {', '.join(extra)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--probe-locations", default="", help="comma-separated Vertex AI locations to test")
    parser.add_argument("--skip", default="", help="comma-separated checks to skip: gemini,drive,sheets")
    args = parser.parse_args()
    skip = {s.strip() for s in args.skip.split(",") if s.strip()}

    load_dotenv(ROOT / ".env")
    settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    project = os.getenv("GCP_PROJECT_ID", "")
    location = os.getenv("GCP_LOCATION", "global")
    model = os.getenv("GEMINI_MODEL", settings["llm"]["default_model"])
    if not project:
        sys.exit("GCP_PROJECT_ID is empty. Copy .env.example to .env and fill it in.")

    print(f"== Artha Brain GCP check: project {project} ==")
    creds = load_credentials()

    if "gemini" not in skip:
        print("-- Gemini via Vertex AI")
        locations = [l.strip() for l in args.probe_locations.split(",") if l.strip()] or [location]
        for loc in locations:
            check_gemini(creds, project, loc, model)
    if "drive" not in skip:
        print("-- Google Drive (read-only)")
        check_drive(creds, os.getenv("DRIVE_FOLDER_ID", "").strip(), settings)
    if "sheets" not in skip:
        print("-- Google Sheets (read-only)")
        check_sheets(creds, os.getenv("REGISTRY_SHEET_ID", "").strip(),
                     os.getenv("REGISTRY_SHEET_TAB", "Registry"), settings)

    fails = sum(1 for s, _, _ in results if s == "FAIL")
    print(f"\n== Summary: {sum(s == 'PASS' for s, _, _ in results)} pass, {fails} fail, "
          f"{sum(s in ('WARN', 'SKIP') for s, _, _ in results)} warn/skip ==")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
