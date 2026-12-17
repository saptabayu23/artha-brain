"""Google credentials: a service account key when configured, otherwise Application Default
Credentials (on the GCP VM: the attached service account, through the metadata server)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from artha_brain.config import ROOT, get_settings

SCOPES = (
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
)


@lru_cache(maxsize=1)
def get_credentials():
    import google.auth
    from google.oauth2 import service_account

    get_settings()  # loads .env
    key_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if key_path:
        path = Path(key_path)
        if not path.is_absolute():
            path = (ROOT / path).resolve()
        return service_account.Credentials.from_service_account_file(str(path), scopes=list(SCOPES))
    os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
    creds, _ = google.auth.default(scopes=list(SCOPES))
    return creds
