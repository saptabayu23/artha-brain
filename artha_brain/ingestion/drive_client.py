"""Read-only access to the pilot folder in Google Drive.

Folder convention (docs/synthetic-documents-spec.md):
    <pilot folder>/<PRJ-xxx-slug>/<internal|restricted>/<file>
    <pilot folder>/<PRJ-xxx-slug>/<file>                     -> internal
Deeper subfolders are allowed; the access level is taken from the first level under the project.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from artha_brain.ingestion.parsers import MIME_DOCX, MIME_GDOC

FOLDER_MIME = "application/vnd.google-apps.folder"
PROJECT_FOLDER_RE = re.compile(r"^(PRJ-\d{3})(?:-[A-Za-z0-9-]+)?$")
ACCESS_LEVELS = ("internal", "restricted")


@dataclass
class DriveFile:
    id: str
    name: str
    mime_type: str
    modified_at: datetime
    web_url: str
    path: tuple[str, ...]          # folder names from the pilot folder down to the file's parent
    project_id: str | None
    access_level: str | None       # None = the folder breaks the convention


def classify(path: tuple[str, ...]) -> tuple[str | None, str | None]:
    """(project_id, access_level) for a file's folder path, or None where the convention is broken."""
    if not path:
        return None, None
    m = PROJECT_FOLDER_RE.match(path[0])
    if not m:
        return None, None
    if len(path) == 1:
        return m.group(1), "internal"
    level = path[1].lower()
    return m.group(1), level if level in ACCESS_LEVELS else None


class DriveClient:
    def __init__(self, credentials) -> None:
        from googleapiclient.discovery import build

        self.service = build("drive", "v3", credentials=credentials, cache_discovery=False)

    def walk(self, folder_id: str, path: tuple[str, ...] = ()) -> Iterator[DriveFile]:
        page_token = None
        while True:
            resp = self.service.files().list(
                q=f"'{folder_id}' in parents and trashed = false",
                fields="nextPageToken, files(id, name, mimeType, modifiedTime, webViewLink)",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                pageSize=200,
                pageToken=page_token,
            ).execute()
            for f in resp.get("files", []):
                if f["mimeType"] == FOLDER_MIME:
                    yield from self.walk(f["id"], path + (f["name"],))
                    continue
                project_id, level = classify(path)
                yield DriveFile(
                    id=f["id"],
                    name=f["name"],
                    mime_type=f["mimeType"],
                    modified_at=datetime.fromisoformat(f["modifiedTime"].replace("Z", "+00:00")),
                    web_url=f.get("webViewLink", ""),
                    path=path,
                    project_id=project_id,
                    access_level=level,
                )
            page_token = resp.get("nextPageToken")
            if not page_token:
                return

    def download(self, f: DriveFile) -> bytes:
        """File content; Google Docs are exported as DOCX so headings and tables survive."""
        from googleapiclient.http import MediaIoBaseDownload

        if f.mime_type == MIME_GDOC:
            request = self.service.files().export_media(fileId=f.id, mimeType=MIME_DOCX)
        else:
            request = self.service.files().get_media(fileId=f.id, supportsAllDrives=True)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        return buf.getvalue()
