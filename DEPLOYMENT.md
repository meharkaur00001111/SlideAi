# Free-tier deployment: Vercel + Render + Supabase

This project deploys as a Next.js frontend on Vercel, a FastAPI backend on Render, and PostgreSQL on Supabase. The Render Blueprint is in `render.yaml`.

## Before starting

Deploy **only this GammaAI folder** as its own GitHub repository. Do not push the parent NexusAI folder. The root `.gitignore` excludes `.env` and local databases; keep `.env.example` as the safe template. Never paste API keys into GitHub, this file, or frontend environment variables.

## 1. Create the Supabase database

1. Create a project at [Supabase](https://supabase.com/dashboard) and choose a database password.
2. In the project, open **Connect** and choose the **Session pooler** connection string (port `5432`). This works when a host cannot reach Supabase's IPv6-only direct database endpoint.
3. Keep the connection string private. It becomes Render's `DATABASE_URL`; use the full string, including its SSL query parameter if shown. The backend accepts Supabase's `postgresql://` scheme.

## 2. Deploy the backend to Render

1. Push this folder as a separate GitHub repository. Import it in [Vercel](https://vercel.com/new) first and note the production domain Vercel assigns (for example, `https://your-project.vercel.app`). The frontend can deploy before its backend URL is configured; it will not work until the environment variable in step 3 is set.
2. In [Render](https://dashboard.render.com/) choose **New → Blueprint** and connect that GammaAI-only repository. Render reads `render.yaml`. When prompted, set:
   - `DATABASE_URL`: the Supabase **Session pooler** string.
   - `CORS_ALLOWED_ORIGINS`: the exact Vercel production origin (no path or trailing slash).
3. Render generates `SECRET_KEY`. Keep that value stable across deploys; changing it signs users out and prevents decrypting saved user Gemini keys.
4. Wait for the service health check to pass. The backend URL should return `{"status":"healthy",...}` at `/health`.

Optional provider variables such as `TAVILY_API_KEY`, `PEXELS_API_KEY`, and `UNSPLASH_ACCESS_KEY` can be added in the Render service dashboard later. Presentation generation uses each signed-in user's Gemini key, not a shared Gemini server key.

## 3. Finish the frontend deployment in Vercel

1. In Vercel, set **Root Directory** to `frontend` and keep the detected Next.js framework/build settings.
2. Add `NEXT_PUBLIC_API_URL` with the Render backend origin, for example `https://ppt-ai-api.onrender.com` (no `/` at the end), then redeploy.
3. Check Render's `CORS_ALLOWED_ORIGINS` is the exact Vercel production origin; update it and redeploy if necessary.
4. Open the Vercel site, register an account, add a personal Gemini key in **Gemini key**, and generate a small deck to smoke-test the deployment.

## Free-tier behavior and current limits

- Render free web services can spin down while idle. The first request can be slow, and a restart during a long generation can interrupt that job. `JOB_QUEUE_MODE=local` intentionally avoids requiring Redis/Celery for this free demo deployment.
- Supabase PostgreSQL stores user accounts, decks, documents, images, and encrypted personal Gemini keys. Chroma document-search vectors are stored on Render's temporary filesystem and can be lost on service replacement; re-upload/re-index source documents if retrieval stops finding them.
- Free-tier quotas, availability, and sleep behavior are controlled by the providers and may change. This setup is suitable for a demo, not a high-availability production service.

## Exact app environment variables

Render Blueprint sets `APP_ENV`, generates `SECRET_KEY`, and sets `JOB_QUEUE_MODE`, `GENERATION_WORKERS`, `EMBEDDING_PROVIDER`, and `CHROMA_PATH`. You provide `DATABASE_URL` and `CORS_ALLOWED_ORIGINS`. Vercel receives `NEXT_PUBLIC_API_URL`. Add optional provider credentials only in Render's private environment settings; never prefix secrets with `NEXT_PUBLIC_`.

There are no Docker, Redis, or separate Celery setup steps for this free-tier configuration.
