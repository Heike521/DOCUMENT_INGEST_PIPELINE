# Dokument Ingest Pipeline

Kurzbeschreibung  
Dieses Repo enthält eine n8n-basierte Ingestion-Pipeline für Dokumente: Upload per Webhook (202 Accepted), asynchrone Verarbeitung (Extract → Embed → Upsert) und Status-Abfrage per Polling-Endpoint. Zusätzlich ist eine Python-GUI enthalten, um Uploads komfortabel auszulösen.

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

## Workflow Architektur

![Ingest API Flow](docs/ingest_API.png)
![Ingest Status API Flow](docs/ingest_status_API.png)
![Worker Subflow](docs/subflow_worker_pozessor.png)

## Inhalt

- `n8n/workflows/ingest_ API.json` – Ingest API (Upload, 202 Accepted)
- `n8n/workflows/ingest_status_API.json` – Status API (Polling)
- `n8n/workflows/subflow_worker_prozessor.json` – Worker-Subflow (Claim → Extract → Embed → Upsert → Finalize)
- `docs/assets/*.png` – Diagramme (Workflow-Screenshots)
- `.env.example` – Beispiel-Konfiguration (ohne echte Secrets)
- `requirements.txt` – Python Dependencies
- `main.py` – Beispiel-Entry (Config-Sanity-Check)
- `ingestion_pipeline.py` – Python GUI (Upload-Client)

## Workflow: Ingest API (202 Accepted Upload)

### Zweck

- Nimmt ein Dokument als `multipart/form-data` (`file`) entgegen.
- Validiert Authentifizierung sowie Dateityp und Größe.
- Berechnet SHA256 und persistiert Datei (S3) + Job-Metadaten (Postgres, `status=queued`).
- Startet den Worker-Subflow asynchron und antwortet sofort mit `202 Accepted` + `job_id` + `status_url`.

## Input

- HTTP **POST** Webhook (n8n) mit `multipart/form-data`
  - Feld: `file` (Binary)
  - (Optional/ANNAHME) Metadaten wie `collection`, `doc_id`/`job_id` werden im Flow gesetzt/ermittelt

## Verarbeitung

- `validate_auth`: Bearer Token Prüfung gegen `$env.INGEST_TOKEN`
- Datei-Checks:
  - Dateigröße gegen `INGEST_MAX_BYTES` (Default 30 MB)
  - MIME/Extension-Whitelist (PDF/DOCX/XLSX + Fallback für `application/octet-stream`)
- `compute_sha256 + extract_to_json`: SHA256 bilden, Metadaten extrahieren
- `persist_s3_put_object`: Upload nach S3 (Key aus Metadaten)
- `ingest_jobs` (Postgres): Insert Job mit Status `queued`
- `call_subflow_worker_prozessor`: Start Worker-Subflow
- `Respond to Webhook`: Antwort mit `202` inkl. `status_url`

## Output

- HTTP Response (JSON), Beispiel:
  - `accepted`: `true`
  - `job_id`: UUID/ID aus Postgres
  - `doc_id`: Dokument-ID (UUID)
  - `collection`: Ziel-Collection (z. B. `documents`)
  - `sha256`: Hash der Datei
  - `status`: `queued`
  - `next.status_url`: Polling-URL (aus `STATUS_URL` oder `N8N_BASE_URL` abgeleitet)
  - `next.poll_after_ms`: Polling-Intervall

## Import in n8n

1. n8n öffnen → **Workflows** → **Import from File**
2. Diese JSONs importieren:
   - `n8n/workflows/ingest_ API.json`
   - `n8n/workflows/ingest_status_API.json`
   - `n8n/workflows/subflow_worker_prozessor.json`
3. Nach dem Import Platzhalter ersetzen:
   - Webhook Path: `your_path_name` (z. B. `datapipeline/ingest`)
   - Embedding URL: `your_embedding_url`
   - Qdrant URL: `your db url`
4. Credentials in n8n sauber hinterlegen (Postgres, S3, ggf. Slack/Qdrant).

## Abhängigkeiten

- n8n (Workflows)
- PostgreSQL (Job-/Status-Tabelle)
- S3-kompatibler Storage (Upload)
- Qdrant (Vector DB) (ANNAHME, erkennbar im Worker-Flow)
- Embedding-Service (lokaler HTTP Endpoint) (ANNAHME, `transform_embed_local`)
- Slack (Benachrichtigungen im Worker) (ANNAHME, Node `message_job_done`)
- Python Client/GUI:
  - `customtkinter`, `tkinterdnd2`, `requests`, `psycopg2-binary`, `pydantic`,
    `pydantic-settings`, `python-dotenv`

## Wichtige Hinweise (Sicherheit)

- **Keine Tokens/Passwörter committen.** Nutze GitHub Secrets / Deployment-Secrets.
- `INGEST_TOKEN` nur als Environment Variable in n8n setzen.
- Setze Rate-Limits/Quota am Gateway/Reverse Proxy (Upload-Endpunkt).
- Erzwinge TLS für Qdrant/Embedding-Endpunkt; nutze Auth (API-Key) via n8n Credentials.

## Empfohlene Repo-Konventionen

- `main` geschützt, Änderungen via PR.
- CI Pflicht (Lint/Smoke-Test), Releases via Tags.
- Workflows nur als geprüfte Exporte committen (keine Credentials im JSON).

## Lizenz

MIT (siehe `LICENSE`).
