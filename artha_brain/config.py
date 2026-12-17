"""Application configuration: secrets and IDs from .env, tunables from config/settings.yaml."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    raw: dict[str, Any]

    # --- Google Cloud ---
    gcp_project_id: str
    gcp_location: str
    gemini_model: str

    # --- Knowledge sources ---
    drive_folder_id: str
    registry_sheet_id: str
    registry_sheet_tab: str

    # --- Database ---
    pg_host: str
    pg_port: int
    pg_db: str
    pg_user: str
    pg_password: str

    @property
    def pg_dsn(self) -> str:
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={self.pg_db} "
            f"user={self.pg_user} password={self.pg_password}"
        )

    @property
    def embedding(self) -> dict[str, Any]:
        return self.raw["embedding"]

    @property
    def chunking(self) -> dict[str, Any]:
        return self.raw["chunking"]

    @property
    def retrieval(self) -> dict[str, Any]:
        return self.raw["retrieval"]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    env = os.getenv
    return Settings(
        raw=raw,
        gcp_project_id=env("GCP_PROJECT_ID", ""),
        gcp_location=env("GCP_LOCATION", "global"),
        gemini_model=env("GEMINI_MODEL", raw["llm"]["default_model"]),
        drive_folder_id=env("DRIVE_FOLDER_ID", ""),
        registry_sheet_id=env("REGISTRY_SHEET_ID", ""),
        registry_sheet_tab=env("REGISTRY_SHEET_TAB", "Registry"),
        pg_host=env("POSTGRES_HOST", "localhost"),
        pg_port=int(env("POSTGRES_PORT", "5432")),
        pg_db=env("POSTGRES_DB", "artha_brain"),
        pg_user=env("POSTGRES_USER", "artha"),
        pg_password=env("POSTGRES_PASSWORD", ""),
    )
