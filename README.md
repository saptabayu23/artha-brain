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
| 1 | Environment preparation | Done except Drive/Sheets check (waiting for pilot documents) |
| 2 | Knowledge store: pgvector, schema, local embeddings | Done (passed on the VM) |
| 3 | Document ingestion from Google Drive | In progress |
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
artha_brain/  application package: config, db, embeddings, google_auth, ingestion/, retrieval/
ui/           Streamlit app (Phase 6)
scripts/      check_server.sh, check_gcp.py, phase2_smoke_test.py, reindex.py
tests/        pytest: parsers, chunker, sensitive scan, indexer
scripts/gcp/  create_vm.sh, vm_bootstrap.sh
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

## Phase 2: knowledge store

Two containers on network `artha-net`:

| Container | Image | Memory limit | Purpose |
| --- | --- | --- | --- |
| `artha-db` | `pgvector/pgvector:0.8.2-pg17` | 1 GB | PostgreSQL 17 + pgvector, port 5432 on localhost only |
| `artha-app` | built from `Dockerfile` (Python 3.12, CPU-only torch) | 3 GB | embeddings, ingestion, later the UI |

Schema (`db/init/002_schema.sql`, applied automatically on the first start):

- `documents`: one row per Drive file, keyed by `(source, source_id)`, with `project_id`, `access_level`, `content_hash`.
- `chunks`: text + `vector(384)` embedding + copied `project_id` / `access_level`; HNSW cosine index, ACL index, full-text `tsvector`.
- `audit_log`: who asked, route, chunk ids sent to the LLM, tokens, latency. No question or answer text, only a SHA-256 hash.

Run on the VM:

```bash
cd /opt/artha-brain && git pull
# set a real database password in .env (only once)
sed -i "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(openssl rand -hex 16)|" .env

docker compose up -d --build        # first build takes a few minutes
docker compose ps                   # artha-db should be "healthy", artha-app "running"

# Phase 2 gate. The first run downloads the embedding model (~470 MB) into the artha-models volume.
docker compose exec artha-app python scripts/phase2_smoke_test.py
docker stats --no-stream
```

Expected (abridged):

```text
-- Database
  [PASS] pgvector extension: 0.8.2
  [PASS] schema tables: ok
-- Embedding model
  [PASS] intfloat/multilingual-e5-small loaded: ...
-- Filtered similarity search
     Q: Bagaimana cara mengatasi latency Qlik Replicate yang tinggi?
        0.8xx  PRJ-001/internal  CDC Issue Log.docx
  [PASS] Cross-lingual: ID question, EN document / relevance: ...
  [PASS] Security: restricted document hidden / access: no forbidden chunks returned
== Summary: all checks passed; peak RSS ... MB ==
```

The access filter is part of the SQL query (`artha_brain/retrieval/vector_search.py`), so a chunk the user may
not read never reaches Python, let alone the LLM.

## Phase 3: document ingestion

Pilot data: approved documents from project JR (copied, not shared from the original folder) plus
1-2 synthetic documents in `restricted/` for the access tests.

```text
Artha Brain Pilot/                 <- DRIVE_FOLDER_ID, shared with artha-brain-app as Viewer
└── PRJ-001-jr/
    ├── internal/                  <- copies of the JR documents
    └── restricted/                <- synthetic test documents with a marker such as ZEBRA-4471
```

Pipeline per file (`artha_brain/ingestion/`):

1. `drive_client.py` lists the folder recursively (read-only) and derives `project_id` / `access_level` from the path.
   Google Docs are exported as DOCX so headings and tables survive.
2. `parsers.py` extracts text: PDF per page, DOCX per heading (tables as `a | b | c` rows), TXT.
3. `sensitive_scan.py` runs locally, before anything is embedded or sent to an LLM:
   - **block** (file not indexed, listed for review): private keys, cloud keys, passwords, secrets,
     credentials in URLs, money amounts (Rp, IDR, USD, juta, miliar ...);
   - **redact** (replaced before chunking): email `[EMAIL]`, phone `[PHONE]`, IPv4 `[IP]`.
   Policy is in `config/settings.yaml`; reviewed false positives go in `config/scan_allowlist.yaml`.
4. `chunker.py` packs paragraphs up to 350 tokens (E5 tokenizer), 50-token overlap, never across a heading/page.
5. `indexer.py` embeds and replaces the document's chunks in one transaction; unchanged files are not
   downloaded; deleted or moved-out files are removed; every run is logged in `audit_log`.

Run on the VM:

```bash
cd /opt/artha-brain && git pull && docker compose up -d --build
# set DRIVE_FOLDER_ID in .env, then recreate the app so it picks up the change:
docker compose up -d artha-app

docker compose exec artha-app python scripts/reindex.py --dry-run   # what would happen, writes nothing
docker compose exec artha-app python scripts/reindex.py             # index
docker compose exec artha-app python scripts/reindex.py             # Phase 3 gate: must report 0 changes
```

Tests (no Google access needed; the indexer test uses `artha-db`):

```bash
docker compose exec artha-app python -m pytest -q tests
```

### Turn off Vertex AI caching (once)

Gemini on Vertex AI caches inputs and outputs for up to 24 hours by default. For the pilot we turn it off
([Vertex AI data governance](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/data-governance)).
Run in Cloud Shell as a project Owner (needs `roles/aiplatform.admin`):

```bash
PROJECT_ID=artha-centralized-brain-poc
curl -X PATCH -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" \
  "https://us-central1-aiplatform.googleapis.com/v1/projects/${PROJECT_ID}/cacheConfig" \
  -d "{\"name\": \"projects/${PROJECT_ID}/cacheConfig\", \"disableCache\": true}"
# verify: should show "disableCache": true
curl -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://us-central1-aiplatform.googleapis.com/v1/projects/${PROJECT_ID}/cacheConfig"
```

## Pilot VM on GCP

The internal server has only ~2 GB RAM free, so the pilot runs on a Compute Engine VM.
`scripts/gcp/create_vm.sh` creates everything (re-runnable):

| Resource | Value |
| --- | --- |
| VM | `artha-brain-vm`, e2-standard-2 (2 vCPU, 8 GB), Ubuntu 24.04, 50 GB pd-balanced, `asia-southeast2-a` |
| Network | `artha-net` / `artha-subnet`, no external IP, Cloud NAT for outbound |
| Access | IAP only: firewall `artha-allow-iap` opens 22 and 8501 to `35.235.240.0/20` |
| Identity | runs as `artha-brain-app`; scopes `cloud-platform`, `drive.readonly`, `spreadsheets.readonly` |
| Schedule | `artha-office-hours`: start 08:00, stop 19:00, Mon-Fri, Asia/Jakarta |

### Create the GCP project (once, manually)

Use a dedicated project so nothing mixes with other work. These commands work in Windows cmd or Cloud Shell:

```bash
gcloud projects create artha-centralized-brain-poc --name="Artha Centralized Brain PoC"
gcloud billing accounts list
gcloud billing projects link artha-centralized-brain-poc --billing-account=<BILLING_ACCOUNT_ID>
gcloud services enable aiplatform.googleapis.com drive.googleapis.com sheets.googleapis.com --project=artha-centralized-brain-poc
```

Project IDs are global. If the ID is taken, pick another and pass it as `PROJECT_ID=<id>` to the script.
Optional: a separate gcloud configuration keeps your laptop's default project untouched:
`gcloud config configurations create artha` then `gcloud config set project artha-centralized-brain-poc`
(switch back with `gcloud config configurations activate default`).

### Create the VM

`create_vm.sh` is a bash script: run it in [Cloud Shell](https://shell.cloud.google.com) (upload the file via the
Cloud Shell menu), not in Windows cmd. It only touches `PROJECT_ID` and asks for confirmation first.

```bash
# 1. In Cloud Shell:
bash create_vm.sh

# 2. Bootstrap the VM (Docker, Compose, 2 GB swap):
gcloud compute scp scripts/gcp/vm_bootstrap.sh artha-brain-vm:~ --zone=asia-southeast2-a --tunnel-through-iap
gcloud compute ssh artha-brain-vm --zone=asia-southeast2-a --tunnel-through-iap
sudo bash ~/vm_bootstrap.sh     # then log out and back in

# 3. On the VM: read-only deploy key for this private repo
ssh-keygen -t ed25519 -f ~/.ssh/artha_deploy -N "" -C artha-brain-vm
cat ~/.ssh/artha_deploy.pub     # add at GitHub > repo Settings > Deploy keys (leave "Allow write" off)
printf 'Host github.com\n  IdentityFile ~/.ssh/artha_deploy\n' >> ~/.ssh/config
cd /opt/artha-brain && git clone git@github.com:saptabayu23/artha-brain.git .

# 4. Checks on the VM (GOOGLE_APPLICATION_CREDENTIALS stays empty in .env)
bash scripts/check_server.sh
python3 -m venv .venv && . .venv/bin/activate && pip install -r scripts/requirements-check.txt
python scripts/check_gcp.py --probe-locations global,asia-southeast1,asia-southeast2
```

Open Streamlit later (Phase 6) from your laptop through IAP, nothing is exposed to the internet:

```bash
gcloud compute start-iap-tunnel artha-brain-vm 8501 --local-host-port=localhost:8501 --zone=asia-southeast2-a
# then browse http://localhost:8501
```

Users who connect need the IAP-secured Tunnel User role (`roles/iap.tunnelResourceAccessor`) on the project.

## Security rules

- Never commit `.env`, `secrets/` or `config/users.yaml` (all gitignored).
- Only synthetic or approved sanitized documents in the pilot folder.
- Google APIs are used with read-only scopes.
