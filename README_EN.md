# Document Ingest Pipeline

Short description  
This repository contains an n8n-based document ingestion pipeline: upload via webhook (202 Accepted), asynchronous processing (Extract → Embed → Upsert), and a status polling endpoint. A Python GUI is included to trigger uploads conveniently.

Badges  
![n8n](https://img.shields.io/badge/n8n-workflows-orange)
![Python](https://img.shields.io/badge/Python-3.x-blue)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-db-blue)
![S3](https://img.shields.io/badge/S3-storage-blue)
![Qdrant](https://img.shields.io/badge/Qdrant-vector--db-brightgreen)
![Slack](https://img.shields.io/badge/Slack-notify-4A154B)

![Build](https://img.shields.io/badge/GitHub_Actions-Build-placeholder-lightgrey)
![Coverage](https://img.shields.io/badge/Coverage-placeholder-lightgrey)
![License](https://img.shields.io/badge/License-MIT-lightgrey)

## Workflow Architecture

![Ingest API Flow](docs/ingest_API.png)
![Ingest Status API Flow](docs/ingest_status_API.png)
![Worker Subflow](docs/subflow_worker_pozessor.png)

## Contents

- `n8n/workflows/ingest_ API.json` – Ingest API (upload, 202 Accepted)
- `n8n/workflows/ingest_status_API.json` – Status API (polling)
- `n8n/workflows/subflow_worker_prozessor.json` – Worker subflow (Claim → Extract → Embed → Upsert → Finalize)
- `docs/assets/*.png` – Diagrams (workflow screenshots)
- `.env.example` – Example configuration (no real secrets)
- `requirements.txt` – Python dependencies
- `main.py` – Example entry point (config sanity check)
- `ingestion_pipeline.py` – Python GUI (upload client)

## Workflow: Ingest API (202 Accepted Upload)

### Purpose

- Accepts a document as `multipart/form-data` (`file`).
- Validates authentication plus file type and size.
- Computes SHA256 and persists the file (S3) + job metadata (Postgres, `status=queued`).
- Triggers the worker subflow asynchronously and responds immediately with `202 Accepted` + `job_id` + `status_url`.

## Input

- HTTP **POST** webhook (n8n) with `multipart/form-data`
  - Field: `file` (binary)
  - (Optional/ASSUMPTION) metadata such as `collection`, `doc_id`/`job_id` is set/derived in the flow

## Processing

- `validate_auth`: Bearer token check against `$env.INGEST_TOKEN`
- File checks:
  - File size against `INGEST_MAX_BYTES` (default 30 MB)
  - MIME/extension allowlist (PDF/DOCX/XLSX + fallback for `application/octet-stream`)
- `compute_sha256 + extract_to_json`: compute SHA256, extract metadata
- `persist_s3_put_object`: upload to S3 (key derived from metadata)
- `ingest_jobs` (Postgres): insert job with `queued` status
- `call_subflow_worker_prozessor`: trigger worker subflow
- `Respond to Webhook`: respond with `202` including `status_url`

## Output

- HTTP response (JSON), example fields:
  - `accepted`: `true`
  - `job_id`: ID/UUID from Postgres
  - `doc_id`: document ID (UUID)
  - `collection`: target collection (e.g. `documents`)
  - `sha256`: file hash
  - `status`: `queued`
  - `next.status_url`: polling URL (derived from `STATUS_URL` or `N8N_BASE_URL`)
  - `next.poll_after_ms`: polling interval

## Import into n8n

1. Open n8n → **Workflows** → **Import from File**
2. Import:
   - `n8n/workflows/ingest_ API.json`
   - `n8n/workflows/ingest_status_API.json`
   - `n8n/workflows/subflow_worker_prozessor.json`
3. Replace placeholders after import:
   - Webhook path: `your_path_name` (e.g. `datapipeline/ingest`)
   - Embedding URL: `your_embedding_url`
   - Qdrant URL: `your db url`
4. Configure credentials in n8n (Postgres, S3, optional Slack/Qdrant).

## Dependencies

- n8n (workflows)
- PostgreSQL (job/status tables)
- S3-compatible storage (uploads)
- Qdrant (vector DB) (ASSUMPTION; referenced by worker flow)
- Embedding service (local HTTP endpoint) (ASSUMPTION; `transform_embed_local`)
- Slack (notifications in worker) (ASSUMPTION; node `message_job_done`)
- Python client/GUI:
  - `customtkinter`, `tkinterdnd2`, `requests`, `psycopg2-binary`, `pydantic`,
    `pydantic-settings`, `python-dotenv`

## Important Notes (Security)

- **Never commit tokens/passwords.** Use GitHub Secrets / deployment secrets.
- Provide `INGEST_TOKEN` to n8n via environment variables only.
- Add rate limits/quotas at your gateway/reverse proxy (upload endpoint).
- Enforce TLS for Qdrant/embedding endpoints; use auth (API keys) via n8n credentials.

## Recommended Repo Conventions

- Protect `main`; use PRs for changes.
- Require CI (lint/smoke tests); create releases via tags.
- Commit only reviewed workflow exports (ensure no credentials are embedded).

## License

MIT (see `LICENSE`).
