# Deploying to Hugging Face Spaces

> **Superseded.** The recommended free deployment is now **Vercel + Render + TiDB Cloud + Qdrant Cloud + Gemini**: see [RENDER_VERCEL_DEPLOYMENT.md](RENDER_VERCEL_DEPLOYMENT.md).
> This guide predates the switch from sentence-transformers/FAISS to Gemini embeddings + Qdrant. Steps that install `torch`, pass `--index https://download.pytorch.org/whl/cpu`, or pre-download the MiniLM model are no longer needed: `pip install -r requirements.txt` is enough, and embeddings use your `GEMINI_API_KEY`. Put configuration in the root `.env` (see `.env.example`).

This guide runs the whole app (frontend and backend) in one **Docker Space** on Hugging Face. At the end it's live at `https://<hf-username>-<space-name>.hf.space`, protected by a password.

## Read this first

| | |
|---|---|
| **Cost** | Hugging Face now requires a **PRO plan ($9/month)** to create Docker Spaces on a personal account. The **CPU Basic** hardware the Space runs on is free: 2 vCPU, 16 GB RAM. For a zero-cost option, see [DEPLOYMENT.md](DEPLOYMENT.md) (Oracle Cloud). |
| **Data resets** | A Space's disk is wiped every time it restarts, sleeps or rebuilds. The demo data reloads automatically, but incidents, uploads and tickets you add are lost. Download any PDF reports you want to keep. |
| **Sleeping** | On free hardware, the Space goes to sleep after a period with no visits. The next visit wakes it, which takes a minute or two, and the data resets. |
| **Password** | The app has no login of its own. Set the `APP_PASSWORD` secret in step 3. Otherwise anyone with the link can change settings and use up your Gemini quota. |

**Why there's no persistent storage:** Hugging Face's only option for keeping data across restarts is Storage Buckets. Buckets are object storage, and a SQLite database shouldn't run on them. Treat the Space as a live demo, not a system of record.

## What's already set up in the repo

These files make the project run as a Space:

| File | What it does |
|---|---|
| `Dockerfile` | Builds the frontend, installs the backend, bakes in the search model, and starts the app on port **7860** as user ID 1000 (both Hugging Face requirements). |
| `.dockerignore` | Keeps `.env`, `.venv`, `node_modules` and local data out of the image. |
| `README.md` | The `---` block at the top is the Space's configuration (`sdk: docker`, `app_port: 7860`). GitHub shows it as a small table, which is normal. |
| `backend/api.py` | Now serves the built frontend itself when `frontend/dist` exists, and asks for a password when `APP_PASSWORD` is set. Local development works the same as before. |

---

## Step 1: Get PRO and a Gemini key

1. Subscribe to PRO at <https://huggingface.co/pricing>.
2. Use a Gemini API key from a Google Cloud project with **no billing account attached**. Then the key can only use the free tier: going over the limit returns errors, never charges.

## Step 2: Create the Space

1. Go to <https://huggingface.co/new-space>.
2. Fill in:
   - **Space name:** for example `enterprise-it-copilot`
   - **SDK:** **Docker**, then **Blank** template
   - **Hardware:** **CPU Basic** (free)
   - **Visibility:** **Public** if you want to share the link. **Private** if only you should open it. Keep the password from step 3 either way.
3. Click **Create Space**.

## Step 3: Add your secrets and settings

In the Space, open **Settings → Variables and secrets** and add the following.

**Secrets** (hidden once saved):

| Name | Value |
|---|---|
| `GEMINI_API_KEY` | your Gemini key |
| `APP_PASSWORD` | a password you choose for logging in to the app |

**Variables** (visible to anyone who can see the Space, so no secrets here):

| Name | Value |
|---|---|
| `COPILOT_PROVIDER` | `gemini` |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` |

The login username is `admin`. To use a different one, add a variable `APP_USERNAME`.

## Step 4: Create a Hugging Face access token

Go to <https://huggingface.co/settings/tokens> → **Create new token** → type **Write** → copy it. You'll use it as the password when Git pushes to the Space.

## Step 5: (Optional) Test the image on your PC first

If you have Docker Desktop, start it, then from the project folder run:

```powershell
docker build -t enterprise-copilot .
docker run --rm -p 7860:7860 --env-file .env enterprise-copilot
```

Open <http://localhost:7860>. If it works here, it should work on Hugging Face too. Press Ctrl+C to stop it. The first build takes several minutes, mostly downloading PyTorch.

## Step 6: Push the code to the Space

From the project folder, in PowerShell:

```powershell
git add Dockerfile .dockerignore README.md .env.example backend/api.py HUGGINGFACE_DEPLOYMENT.md DEPLOYMENT.md OVERVIEW.md
git commit -m "Add Hugging Face Docker Space deployment"
git push origin main

git remote add hf https://huggingface.co/spaces/<hf-username>/<space-name>
git push --force hf main
```

When Git asks you to sign in, use your **Hugging Face username**, and paste the **token from step 4** as the password.

`--force` is only needed this first time. It replaces the placeholder files Hugging Face put in the new Space.

## Step 7: Watch the build

Open your Space page. The status goes **Building → Running**. Click **Logs** to follow along. The first build takes about 5–10 minutes.

## Step 8: Check that it works

1. Open the app's direct address, `https://<hf-username>-<space-name>.hf.space`. The password prompt doesn't always appear inside the embedded view on huggingface.co, so use the direct address.
2. Log in with `admin` and your `APP_PASSWORD`.
3. Go to **Settings**. It should show Gemini with your model, and **Test connection** should succeed.
4. Click **Run demo → Upgrade blocked**. The timeline should fill in stage by stage and end with a recommendation to upgrade the VPN client.

If all of that works, the deployment is done.

---

## Updating the Space

After you change the code:

```powershell
git add -A
git commit -m "Describe your change"
git push origin main
git push hf main
```

Every push to `hf` rebuilds the Space, and that resets its data.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| **Can't create a Docker Space** | Your account isn't on PRO. See step 1. |
| **Push rejected / authentication failed** | Use your Hugging Face username, and a token with **Write** access as the password. On Windows, an old saved login can get in the way: remove `huggingface.co` from Windows Credential Manager and push again. |
| **Build fails** | Open **Logs** and look at the first error. If it's during `npm ci` or the `uv pip install` step, try the local build from step 5 to reproduce it. |
| **Status stays "Starting" or shows an error after building** | Check the **Container** logs. The app must listen on port 7860; the Dockerfile and `README.md` already set this up. |
| **"Configure Gemini or Groq with a model and API key in Settings"** | The `GEMINI_API_KEY` secret or `GEMINI_MODEL` variable is missing, or Settings was saved with an empty Model field. Fix it in step 3, then **Restart** the Space (or fill in the Model field on the Settings page). |
| **Password prompt never appears / everything says 401** | Open the direct `*.hf.space` address, not the embedded page on huggingface.co. |
| **My incidents disappeared** | The Space restarted, slept or rebuilt. This is expected, because Space storage isn't persistent. |
| **"Provider rate limit reached"** | You've hit Gemini's free-tier limit. Wait and retry. |
