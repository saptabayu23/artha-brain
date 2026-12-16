# Artha Centralized Brain - Starter Package

Technical feasibility PoC: natural-language Q&A over project documents (Google Drive) and a structured project registry (Google Sheets), with source citations and document-level access control.

```text
Pilot users -> Streamlit UI -> Python RAG app -+-> PostgreSQL + pgvector (local embeddings, multilingual-e5-small)
                                               +-> Google Sheets project registry (deterministic queries)
                                               +-> Gemini via Vertex AI (google-genai SDK)
Google Drive pilot folder -> ingestion -> chunking -> embeddings -> pgvector
```

## Status

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Environment preparation | In progress |
| 2-3 | Knowledge store and document ingestion | Not started |
| 4-6 | RAG, registry, UI, access control | Not started |
| 7 | Evaluation and demo | Not started |

## Key design decisions

- **No LangChain.** A small custom RAG pipeline is easier to debug and replace piece by piece.
- **`google-genai` SDK** for Gemini on Vertex AI (the old `vertexai.generative_models` module was shut down on 2026-06-24).
- **Routing by Gemini function calling.** The model chooses between `query_projects` (registry) and `search_documents` (RAG); all filtering and counting is done in Python.
- **Access control in SQL, before the LLM.** Drive folder convention `PRJ-xxx-slug/{internal,restricted}/` sets each chunk's `project_id` and `access_level`; `config/users.yaml` maps users to projects and levels.
- **Model is configuration.** Default `gemini-3.5-flash-lite`; compared against `gemini-3.8-flash` in Phase 7.

## Repository layout

```text
config/       settings.yaml (non-secret), users.example.yaml
secrets/      gitignored: gcp-sa.json
db/init/      SQL run on first database start (Phase 2)
artha_brain/  application package (Phase 2 onward)
ui/           Streamlit app (Phase 6)
scripts/      check_server.sh, check_gcp.py, reindex.py
eval/         questions.yaml, run_eval.py
docs/         synthetic-documents-spec.md
```

Naming: containers `artha-db`, `artha-app`; database `artha_brain`; GCP project `artha-centralized-brain-poc`; service account `artha-brain-app`.

## Phase 1: run the checks

### 1. Server

```bash
bash scripts/check_server.sh
```

Expect `0 fail`. Warnings about CPU or RAM below the recommended size are acceptable for the pilot.

### 2. Google Cloud and Workspace

```bash
cp .env.example .env              # then fill in DRIVE_FOLDER_ID and REGISTRY_SHEET_ID
# place the service account key at secrets/gcp-sa.json, then:
chmod 600 secrets/gcp-sa.json

python3 -m venv .venv && . .venv/bin/activate
pip install -r scripts/requirements-check.txt

python scripts/check_gcp.py
python scripts/check_gcp.py --probe-locations global,asia-southeast1,asia-southeast2 --skip drive,sheets
```

Expected output (abridged):

```text
-- Gemini via Vertex AI
  [PASS] Gemini gemini-3.5-flash-lite @ global: 'ARTHA OK' in 1.2s (input 9 / output 3 tokens)
-- Google Drive (read-only)
        /PRJ-001-cdc-poc/internal/Project Overview  [PRJ-001 / internal]
  [PASS] Drive: 18 files found, 18 of a supported type
-- Google Sheets (read-only)
  [PASS] Sheets: all 17 columns present, 6 project rows
== Summary: 3 pass, 0 fail, 0 warn/skip ==
```

Files marked `!!` in the Drive listing break the folder convention in `docs/synthetic-documents-spec.md`.

## Security rules

- Never commit `.env`, `secrets/` or `config/users.yaml` (all gitignored).
- Only synthetic or approved sanitized documents in the pilot folder.
- Google APIs are used with read-only scopes.
