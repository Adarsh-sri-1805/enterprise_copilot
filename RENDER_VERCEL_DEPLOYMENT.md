# Free Cloud Deployment: Vercel + Render + TiDB Cloud + Qdrant Cloud + Gemini

At the end of this guide the React frontend runs on Vercel, the FastAPI + CrewAI backend on Render's free plan (native Python, no Docker), the database on TiDB Cloud Starter, vectors on Qdrant Cloud, and the LLM and embeddings on Gemini. Upstash Redis and Sentry are optional. Every service has a free tier; TiDB, Render and Vercel don't ask for a credit card (Qdrant: see step 3).

All commands are Windows PowerShell, run from the project folder (`enterprise_copilot`).

```
Browser ──► Vercel (static React build, VITE_API_URL baked in)
   │
   └──── HTTPS + Bearer token ──► Render Free: uvicorn, 1 worker (FastAPI + CrewAI Flow)
                                     ├── TiDB Cloud Starter   (MySQL protocol, TLS)   all app data + uploaded originals
                                     ├── Qdrant Cloud         (REST, API key)         768-d vectors, rebuilt from TiDB
                                     ├── Gemini API                                   LLM + gemini-embedding-001
                                     ├── Upstash Redis (opt.) (REST)                  embedding + search cache
                                     └── Sentry (opt.)                                errors
```

TiDB is the source of truth. Qdrant only holds vectors derived from TiDB rows, so losing the Qdrant collection costs a reindex, not data.

---

## 1. Before you start

You need: the GitHub repository, a Gemini API key (you already have one in `.env`), and the local setup from [README.md](README.md) working (`.venv` exists).

Push the current code, since Render and Vercel deploy from GitHub:

```powershell
git status                      # .env must NOT be listed; it is git-ignored
git add -A
git commit -m "Prepare free-tier cloud deployment"
git push
```

Generate two secrets and keep them in a password manager or notepad (not in git):

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print('APP_PASSWORD   =', secrets.token_urlsafe(12)); print('APP_SECRET_KEY =', secrets.token_urlsafe(48))"
```

`APP_PASSWORD` is what people type on the sign-in screen. You may choose your own instead. `APP_SECRET_KEY` signs sign-in tokens; Render can also generate it for you (step 5).

## 2. TiDB Cloud Starter (database)

1. Sign up at https://tidbcloud.com (no credit card) and create a **Starter** cluster. Pick region **AWS Singapore (ap-southeast-1)**, close to Render's Singapore region.
2. Open the cluster → **SQL Editor** and run:
   ```sql
   CREATE DATABASE IF NOT EXISTS enterprise_copilot;
   ```
3. Click **Connect**. Choose **Public** endpoint, then **Generate Password** (shown once; copy it). Note the **host**, **port** (4000) and **user**. The user includes a cluster prefix, like `3pTAoNNegb47Uc8.root`; the prefix is required.
4. Build your URL:
   ```
   mysql+pymysql://<USER>:<PASSWORD>@<HOST>:4000/enterprise_copilot
   ```
   If the password contains `@ : / # ? %`, URL-encode it:
   ```powershell
   .\.venv\Scripts\python.exe -c "import urllib.parse,getpass; print(urllib.parse.quote(getpass.getpass('TiDB password: '), safe=''))"
   ```
   Don't add `?ssl...` parameters. The app turns on verified TLS automatically for any non-local host (TiDB requires TLS).

The free quota (per instance, at the time of writing: 5 GiB row storage and 50 million Request Units a month) is far more than this app needs. Beyond it, TiDB refuses new connections until the next month.

## 3. Qdrant Cloud (vectors)

1. Sign up at https://cloud.qdrant.io and create a **Free** cluster (1 GB RAM, 0.5 vCPU, 4 GB disk). Choose an AWS region in Asia if offered.
2. In the cluster's detail page open **API Keys → Create**. Copy the key (shown once). Keys expire after 90 days by default; choose a longer expiry if offered and note the date.
3. Copy the cluster URL. It looks like `https://<id>.<region>.<cloud>.cloud.qdrant.io`. Use it without a port; HTTPS on 443 works.

Two Qdrant free-tier rules to know:
* **An unused free cluster is suspended after 1 week and deleted after 4 weeks.** Reactivate it from the Qdrant console. If it's deleted, create a new one, update `QDRANT_URL` / `QDRANT_API_KEY` on Render, and the app rebuilds the vectors from TiDB at the next start.
* Qdrant's docs mention providing billing information before creating a cluster. If it insists on a card you don't have, skip Qdrant Cloud: leave `QDRANT_URL` empty on Render. The app then keeps vectors in an embedded Qdrant on Render's temporary disk and rebuilds them from TiDB at every start (about 50 entries: one Gemini batch call, or none when Upstash has them cached). Search results are empty for the few seconds that rebuild takes after each wake-up. This is the configuration the memory figures in section 9 were measured with.

## 4. Optional services

**Upstash Redis** (caches embeddings and search results; the app works without it):
https://console.upstash.com → **Create Database** (free: 500K commands/month, 250 MB). On the database page copy the **REST** endpoint (`https://<name>.upstash.io`) and the standard **token**, not the read-only one.

**Sentry** (error reports): https://sentry.io → new **Python / FastAPI** project → copy the **DSN**. Request bodies are never sent; cookies, auth headers and secret-looking values are removed.

## 5. Prepare the database from your PC (once)

Run these from your PC against the cloud services. `$env:` variables apply only to this PowerShell window and override `.env`, so your local setup stays unchanged.

```powershell
$env:DATABASE_URL   = "mysql+pymysql://<USER>:<PASSWORD>@<HOST>:4000/enterprise_copilot"
$env:QDRANT_URL     = "https://<id>.<region>.<cloud>.cloud.qdrant.io"   # or "" for the embedded fallback
$env:QDRANT_API_KEY = "<qdrant key>"
# optional:
# $env:UPSTASH_REDIS_REST_URL = "https://<name>.upstash.io"; $env:UPSTASH_REDIS_REST_TOKEN = "<token>"

.\.venv\Scripts\python.exe -m backend.manage check --probe     # connects to everything, embeds one test string
.\.venv\Scripts\python.exe -m backend.manage init-db           # creates the tables; never drops or alters existing ones
```

`check` should show `"dialect": "mysql"`, `missing_tables` (all of them before `init-db`, an empty list after), and `"actual_dimensions": 768`.

**Keep your local data (optional).** Stop the local backend first so SQLite has written everything, then:

```powershell
.\.venv\Scripts\python.exe -m backend.manage migrate-sqlite --source runtime\workbench.sqlite3 --dry-run
.\.venv\Scripts\python.exe -m backend.manage migrate-sqlite --source runtime\workbench.sqlite3
.\.venv\Scripts\python.exe -m backend.manage reindex
```

* The source is opened **read-only**; your SQLite file is never modified or deleted.
* Rows are copied parent tables first, keeping their IDs. The command refuses to run if the target already has data, unless you add `--merge` (copies only rows whose IDs don't exist yet; never updates or deletes).
* Run it **before** the first Render start: on an empty database the app loads the demo data, and the migration would then refuse.
* Skip migration entirely if you only want the demo data. Render loads it on first start.

**Real cloud tests (optional):** each test skips with a reason when its credential is missing.

```powershell
$env:RUN_CLOUD_TESTS = "1"
$env:CLOUD_TEST_DATABASE_URL = $env:DATABASE_URL
$env:CLOUD_TEST_QDRANT_URL = $env:QDRANT_URL; $env:CLOUD_TEST_QDRANT_API_KEY = $env:QDRANT_API_KEY
.\.venv\Scripts\python.exe -m pytest tests\test_cloud_integration.py -v -rs
```

Close this PowerShell window afterwards so the cloud credentials don't linger in it.

## 6. Render (backend)

1. Sign up at https://render.com with GitHub. **New → Blueprint**, select the repository. Render reads [render.yaml](render.yaml): one free web service `enterprise-copilot-api` in Singapore, built with `pip install -r requirements.txt` and started with uvicorn (1 worker).
2. Render asks for the values marked `sync: false`:

   | Variable | Value |
   | --- | --- |
   | `GEMINI_API_KEY` | your Gemini key |
   | `DATABASE_URL` | the TiDB URL from step 2 |
   | `QDRANT_URL` / `QDRANT_API_KEY` | from step 3 (leave `QDRANT_URL` empty for the embedded fallback) |
   | `APP_PASSWORD` | from step 1 |
   | `CORS_ORIGINS` | `https://<your-vercel-project>.vercel.app` (you can fix it after step 7) |

   Use the existing Qdrant collection: `render.yaml` sets `QDRANT_COLLECTION_NAME=enterprise-copilot`. **Do not set `DATABASE_SSL_CA`** on Render. Your local value points to a file on your PC; without it the app uses the bundled CA list, which includes TiDB's certificate authority. If the variable points at a missing file, the app logs a warning and falls back to that list.
   `APP_SECRET_KEY` is generated by Render. Everything else (model names, 768 dimensions, one investigation at a time, JSON logs, thread limits) is preset in `render.yaml`.
3. **Apply**. The first build takes a few minutes. Your API URL is shown at the top of the service, e.g. `https://enterprise-copilot-api.onrender.com`.
4. Optional extras go under **Environment → Add Environment Variable**: `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, `SENTRY_DSN`, `CORS_ORIGIN_REGEX`. Saving triggers a redeploy.

Check it:

```powershell
$api = "https://enterprise-copilot-api.onrender.com"     # your URL
Invoke-RestMethod "$api/api/health"                         # wakes the service; first call can take ~1 minute
$token = (Invoke-RestMethod -Method Post "$api/api/auth/token" -ContentType "application/json" `
          -Body (@{ password = Read-Host "APP_PASSWORD" } | ConvertTo-Json)).token
Invoke-RestMethod "$api/api/health/ready?probe=true" -Headers @{ Authorization = "Bearer $token" } | ConvertTo-Json -Depth 4
```

`ready` reports `database`, `vector_store`, `embeddings`, `cache`, `knowledge_index` and `llm`. It returns HTTP 503 with details when something is misconfigured.

## 7. Vercel (frontend)

1. Sign up at https://vercel.com with GitHub. **Add New → Project**, import the repository.
2. Set **Root Directory** to `frontend`. Framework **Vite** is detected; build settings come from [frontend/vercel.json](frontend/vercel.json).
3. Under **Environment Variables** add `VITE_API_URL` = your Render URL, e.g. `https://enterprise-copilot-api.onrender.com`. Use no trailing slash and no `/api`. It is baked into the build, so after changing it choose **Redeploy**.
4. **Deploy**. Note the production URL, e.g. `https://enterprise-copilot.vercel.app`.
5. If it differs from what you entered on Render, set Render's `CORS_ORIGINS` to exactly this URL (scheme included, no trailing slash, comma-separate several). For Vercel preview URLs add `CORS_ORIGIN_REGEX`, e.g. `^https://enterprise-copilot(-[a-z0-9-]+)?\.vercel\.app$`.

## 8. End-to-end check

1. Open the Vercel URL. A sign-in screen appears; enter `APP_PASSWORD`. The token is kept for the browser tab (12 hours) and is only ever sent in the `Authorization` header. Live updates, PDF downloads and document links use a 60-second ticket that is valid for that one URL (`POST /api/auth/ticket`).
2. **Dashboard** loads incidents. **Settings** shows `Embeddings: gemini · gemini-embedding-001 · 768 dimensions`.
3. **Run demo** → the stage timeline streams live → approve → **Verify recovery** → resolved.
4. **Incidents → (an incident) → Download PDF report** downloads the PDF.
5. Render → **Logs** shows one JSON object per line (`event`, `request_id`, `duration_ms`). Secrets and tokens are redacted.

## 9. Living with the free tiers

* **Spin-down:** Render stops a free service after 15 minutes without requests. The next request wakes it in about a minute, plus app start-up. On wake the app checks the database, imports CrewAI in the background, and syncs vectors (only changed entries are embedded). Open `/api/health` a minute before a demo.
* **Restarts:** Render may restart free services at any time. A restart interrupts a running investigation. It is then shown as interrupted, never as successful, and **Retry** re-runs it. Duplicate launches are refused (HTTP 409).
* **Memory (512 MB):** measured locally on Windows 11 with exactly `requirements.txt`, during start-up, CrewAI preload, one real Gemini investigation and verification: peak working set **246 MB**, committed memory **245 MB** with the thread limits from `render.yaml` (790 MB without them). This was not measured on Linux or on Render itself. Check **Metrics** on the Render service after your first investigations. If Render reports "out of memory", set `PRELOAD_AGENT_RUNTIME=false` and keep `MAX_CONCURRENT_INVESTIGATIONS=1`.
* **CPU (0.1 CPU):** importing CrewAI took 7–25 s on a desktop and will take longer on Render; that's why it runs in the background at start-up. Investigations spend most of their time waiting for Gemini, so the small CPU matters mostly at start-up.
* **Ephemeral disk:** nothing important is written to Render's disk. Uploaded originals (up to `EVIDENCE_MAX_STORED_BYTES`, 5 MB) are stored in TiDB with their SHA-256; reports are generated on demand.
* **Gemini free tier:** rate limits apply (embedding requests retry 429s with back-off), and Google may use free-tier inputs to improve its products. Don't upload confidential documents.

## 10. Changing things later

| Change | What to do |
| --- | --- |
| Code | `git push`. Render and Vercel redeploy automatically. |
| Embedding model or dimensions | Set `EMBEDDING_MODEL` / `EMBEDDING_DIMENSIONS` on Render, then from your PC (step 5 variables set) run `python -m backend.manage reindex --recreate`. Until then search returns a clear "needs reindex" error; the app never mixes vectors from two models. |
| New tables after an update | Created automatically at start-up (`init-db` logic: create missing only, never drop or alter). |
| Rotate the password | Change `APP_PASSWORD` on Render; everyone signs in again. |
| Qdrant key expired | Create a new key, update `QDRANT_API_KEY` on Render. |
| Back up data | Use TiDB Cloud's backup/export features (see its docs), or `mysqldump` against the TiDB host. Qdrant needs no backup (rebuilt from TiDB). |

## 11. Troubleshooting

| Symptom | Cause / fix |
| --- | --- |
| Browser console: *blocked by CORS policy* | `CORS_ORIGINS` on Render must equal the page origin exactly, e.g. `https://enterprise-copilot.vercel.app` (no trailing slash). |
| Frontend says it can't reach the API | `VITE_API_URL` missing or wrong → fix it on Vercel and **Redeploy**. Or the Render service is waking up; wait a minute. |
| Sign-in keeps reappearing | Token expired, or `APP_SECRET_KEY` / `APP_PASSWORD` changed. Sign in again. |
| `Access denied for user` (TiDB) | Username missing its prefix (`xxxx.root`), or the password needs URL-encoding (step 2). |
| `Can't connect to MySQL server` / SSL errors | Wrong host or port (4000). Don't add SSL parameters to the URL. TLS is automatic. `DATABASE_SSL=require` forces it. |
| `PostgreSQL URLs are not supported` | Use the MySQL-protocol URL from TiDB, `mysql+pymysql://…`. |
| Qdrant `HTTP 401/403` | API key wrong or expired. |
| Qdrant connection fails after a quiet week | Free cluster suspended; reactivate it in the Qdrant console. |
| Search: *Knowledge index needs a full reindex* | Embedding model or dimensions changed → `python -m backend.manage reindex --recreate`. |
| Search returns 503 *embedding* errors | `GEMINI_API_KEY` missing or invalid, or rate-limited. Investigations still run with device and log evidence. |
| Render build fails on Python version | `.python-version` pins 3.12. Don't also set `PYTHON_VERSION` unless it's a full version like `3.12.11`. |
| Render: *Ran out of memory* | See section 9. |
| Investigation stuck after a deploy | It's marked interrupted within about two minutes (`RUN_LEASE_TIMEOUT_SECONDS` + heartbeat). Press **Retry**. |

Older guides ([DEPLOYMENT.md](DEPLOYMENT.md), [HUGGINGFACE_DEPLOYMENT.md](HUGGINGFACE_DEPLOYMENT.md), [STUDENT_DEPLOYMENT.md](STUDENT_DEPLOYMENT.md)) describe single-server alternatives and predate this setup.
