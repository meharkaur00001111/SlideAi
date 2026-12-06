# PPT AI – Presentation Studio

PPT AI is a standalone app in this folder. It is kept separate from the sibling NexusAI project. It provides account registration/login, private presentation storage, AI-assisted generation, a slide editor, and editable PowerPoint/PDF exports.

## Features

- Next.js, React, TypeScript, Tailwind CSS frontend and FastAPI REST API.
- Account registration, login/logout, bearer sessions, tenant-isolated presentations, document retrieval, and private uploaded slide images.
- LangGraph flow for prompt analysis, outline, optional Tavily research, structured slide content, semantic layout selection, quality review, and a bounded revision pass.
- Gemini generation with validated structured JSON, transient-model failover, and usage logging. A signed-in user must save a personal Gemini API key before generating a deck; that exact key is used for the user's text generation. Keys are encrypted at rest and never returned to the browser.
- Credit-saving generation performs prompt analysis, outline creation, quality checks, and repairs locally, leaving one structured Gemini text call per deck in the normal case. Automatic image search can add up to eight Unsplash/Pexels photos; auto mode uses Gemini image credits only when no stock-photo provider is configured.
- Optional Unsplash/Pexels image search or explicitly selected Gemini image generation with source attribution; no fabricated placeholder images are used when a provider is unavailable.
- SQLite by default, PostgreSQL support, persisted generation jobs, optional Celery/Redis worker mode, and optional SQLite/PostgreSQL LangGraph checkpoints.
- Document upload and retrieval for PDF, DOCX, and TXT. ChromaDB is preferred when installed; persistent local lexical feature hashing is the offline fallback. Gemini embeddings can be enabled with `EMBEDDING_PROVIDER=gemini`.
- Editor with autosave, undo/redo, drag reorder, text and theme styling, multiple layouts, slide images, editable charts, speaker notes, and slide operations.
- Editor text formatting, keyboard shortcuts, removable text/shape elements, editable tables, and image size controls.
- Thirteen themes, editable PowerPoint shapes/text/charts/images, and PDF export.

## Run locally

From this directory, copy `.env.example` to `.env` and set a unique random `SECRET_KEY`. Each user signs in and adds their own Gemini API key from **Gemini key**. The shared server `GEMINI_API_KEY`, if configured, is not used for deck text generation.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

In another terminal:

```powershell
cd frontend
npm install
npm run dev -- --port 3000
```

Open `http://localhost:3000`; API docs are at `http://localhost:8000/docs`.

## Run with Docker

Copy `.env.example` to `.env`, set `SECRET_KEY` and a strong `POSTGRES_PASSWORD`, then run:

```powershell
docker compose up --build
```

Compose starts PostgreSQL, Redis, the API, a Celery worker, and the web frontend. Docker and external provider calls must be available on the host for this option.

## Configuration

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Signs sessions; use a unique random secret. |
| `DATABASE_URL` | SQLAlchemy URL; local default is SQLite. |
| `GEMINI_API_KEY` | Optional server key for explicitly configured Gemini image generation or embeddings; never used for a user's deck text generation. |
| `GEMINI_MODEL` | Primary text model; defaults to `gemini-3.5-flash`. |
| `GEMINI_FALLBACK_MODELS` | Models tried on transient 429/5xx responses; default is `gemini-3.6-flash,gemini-3.8-flash`. |
| `GEMINI_TIMEOUT_MS` | Gemini request timeout. |
| `GEMINI_IMAGE_MODEL` | Image model used when `IMAGE_PROVIDER=gemini` or auto mode has no stock-photo provider configured. |
| `PEXELS_API_KEY` | Enables attributed Pexels image search. |
| `IMAGE_PROVIDER` | `auto`, `none`, `unsplash`, `pexels`, or `gemini`. Auto mode prefers stock-photo providers to conserve Gemini image credits. |
| `UNSPLASH_ACCESS_KEY` | Enables attributed Unsplash search for slide visuals. |
| `MAX_AUTO_IMAGES_PER_DECK` | Maximum number of automatically selected visuals. |
| `TAVILY_API_KEY` | Enables optional live web research. |
| `EMBEDDING_PROVIDER` | `local_hashing` (offline default) or `gemini`. |
| `CHROMA_PATH` | Persistent Chroma storage directory. |
| `JOB_QUEUE_MODE` | `local` (default), `auto`, or `celery`. |
| `REDIS_URL` | Broker URL for Celery jobs. |
| `CELERY_RESULT_BACKEND` | Celery task result backend; defaults to the configured Redis URL. |
| `CHECKPOINT_SQLITE_PATH` | Optional persistent LangGraph checkpoint database path. |
| `NEXT_PUBLIC_API_URL` | Backend URL used by the browser. |
| `CORS_ALLOWED_ORIGINS` | Exact browser origins, comma separated. |
| `APP_ENV` | Set to `production` for stricter startup configuration checks. |

## API and tests

The API includes auth, generation and job status/cancellation, presentation CRUD/duplication, slide CRUD/revision/reorder, document upload/retrieval/deletion, image management, and PPTX/PDF export endpoints.

Run backend checks from `backend/` with `python -m pytest tests -q`.

For local Celery mode, install backend requirements, start Redis, set `JOB_QUEUE_MODE=celery` in `.env`, and start the worker in a second backend terminal:

```powershell
celery -A app.celery_app:celery_app worker --loglevel=INFO --queues=presentations
```

The worker and API must use the same database, `REDIS_URL`, `SECRET_KEY`, and provider configuration. `JOB_QUEUE_MODE=local` keeps generation in the API process. `auto` tries Celery and falls back to the local worker if Celery or Redis is unavailable.

## Scope and live service requirements

Live Gemini generation, Gemini embeddings/images, Tavily research, image search, Redis/Celery, and PostgreSQL require their corresponding credentials or services. Each user must configure a personal Gemini key to generate a deck; the app will not substitute the shared server key or create a scaffold in the generation endpoint. Personal Gemini keys are encrypted with the stable `SECRET_KEY`; back it up and keep it unchanged to retain access to saved keys. Local fallback vectors are lexical feature vectors, not pretrained semantic embeddings. PDF export uses ReportLab and does not require LibreOffice. Provider integrations can be exercised with credentials in the user environment; mocked tests do not establish account-level service availability.

## Production notes

Use a managed PostgreSQL database and Redis service, set `APP_ENV=production`, configure a unique 48-character `SECRET_KEY`, and provide exact HTTPS browser origins in `CORS_ALLOWED_ORIGINS`. Users must save their own Gemini key in account settings for deck text generation. Restrict database and Redis network access, terminate TLS at a trusted reverse proxy, and store server credentials in the deployment platform's secret manager. The Docker Compose file is intended for local/container evaluation; it is not a hardened public deployment by itself. Apply database backups and monitor API/worker logs before inviting users.

## Troubleshooting

- A 428 from `POST /generate` means add your personal key through **Gemini key** before creating a deck.
- If `JOB_QUEUE_MODE=celery` returns 503, confirm Redis is reachable from the API and that the `presentations` queue worker is running. Use `local` for development without Redis.
- If the browser reports an API connection or CORS error, verify `NEXT_PUBLIC_API_URL` and `CORS_ALLOWED_ORIGINS`, then restart the web and API processes.
- Image search needs `PEXELS_API_KEY`; Gemini visual generation uses `GEMINI_API_KEY`. The app skips missing providers and records source attribution for returned images.

# Image configuration

The landing page uses Unsplash-hosted editorial photos. For matching Unsplash photos to slide topics and embedding them in PPTX/PDF exports, set `UNSPLASH_ACCESS_KEY` in `.env`. Create an Unsplash developer application at [unsplash.com/developers](https://unsplash.com/developers) and copy its Access Key. PPT AI triggers Unsplash's download tracking endpoint and includes photographer/photo attribution in exports. Without the key, configured Pexels or Gemini image providers can still supply slide visuals.

## Personal Gemini keys

After sign-in, open **Gemini key**, paste a key from [Google AI Studio](https://aistudio.google.com/app/apikey), and save. The API returns only whether a key is saved and its last four characters; it cannot retrieve the saved key. The stable `SECRET_KEY` in `.env` encrypts account keys, so keep that value backed up and unchanged. Each user's Gemini usage is billed to the owner of their key. Deck text generation always uses the signed-in user's saved key and will not fall back to the server's shared key.
