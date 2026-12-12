# Free Deployment for a College Project (no credit card)

> **Superseded.** The recommended free deployment is now **Vercel + Render + TiDB Cloud + Qdrant Cloud + Gemini**: see [RENDER_VERCEL_DEPLOYMENT.md](RENDER_VERCEL_DEPLOYMENT.md).
> This guide predates the switch from sentence-transformers/FAISS to Gemini embeddings + Qdrant. Steps that install `torch`, pass `--index https://download.pytorch.org/whl/cpu`, or pre-download the MiniLM model are no longer needed: `pip install -r requirements.txt` is enough, and embeddings use your `GEMINI_API_KEY`. Put configuration in the root `.env` (see `.env.example`).

Two options, neither needs a credit card:

| | **A. GitHub Codespaces** | **B. Azure for Students** |
|---|---|---|
| Best for | Live demos, viva, presentations | A link that works anytime (e.g. submitted for evaluation) |
| Needs | A GitHub account | Your college email address |
| Free amount | 120 core-hours/month (≈60 hours on a 2-core machine) | $100 credit, valid 12 months |
| Server | 2 cores, 8 GB RAM | You choose (guide uses 2 vCPU, 4 GB RAM) |
| Always on? | No. You start it before a demo, and it stops when idle (max 4 h idle, 12 h total) | Yes, until you stop it or the credit runs out |
| Setup time | ~15 minutes | ~45 minutes |
| Data kept? | Yes, until you delete the codespace | Yes |

**If you're not sure, start with A.** It's quicker, needs no verification, and is enough to show the project. Use B if someone has to open your link at a time you can't control.

**Use a free Gemini key for both:** take it from a Google Cloud project with **no billing account attached**. Then the key can only use the free tier and can never create a bill.

---

## Before either option: push the latest code to GitHub

Both options run the code from your GitHub repo, so commit and push your local changes first. From the project folder:

```powershell
git add -A
git commit -m "Add deployment setup"
git push origin main
```

`.env` is in `.gitignore`, so your API key isn't pushed.

---

## Option A: GitHub Codespaces

A codespace is a Linux machine in the cloud, opened from your repo in the browser. You start the app there and share a public link.

**Rule to know:** GitHub's terms don't allow using Codespaces to host production apps. Use it to **demo** your project, then stop it. Don't leave it running as a permanent public website.

### A1. Allow longer idle time (one-time)

GitHub → your profile picture → **Settings → Codespaces → Default idle timeout** → set **240** minutes. Otherwise the codespace stops after 30 minutes without activity.

### A2. Create the codespace

On your repo page on GitHub: **Code → Codespaces → Create codespace on main**. A VS Code editor opens in your browser. The terminal is at the bottom (open it with **Ctrl+`** if it's hidden).

### A3. Install everything (first time only, ~10 minutes)

In the codespace terminal:

```bash
# Node 22 (needed to build the frontend)
nvm install 22

# Python 3.12 + backend packages
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env
uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python \
  --index https://download.pytorch.org/whl/cpu \
  --index-strategy unsafe-best-match \
  -r requirements.txt

# Build the frontend (the backend serves it)
cd frontend && npm ci && npm run build && cd ..
```

### A4. Create `.env`

```bash
cp .env.example .env
code .env
```

Fill in these lines and save (Ctrl+S):

```
COPILOT_PROVIDER=gemini
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=your-key-here
APP_PASSWORD=choose-a-password
```

**Don't skip `APP_PASSWORD`.** A public Codespaces link has no login of its own, so without it anyone with the link can use the app and your Gemini quota. The login username is `admin`.

### A5. Start the app

```bash
.venv/bin/python -m uvicorn backend.api:app --host 0.0.0.0 --port 8000
```

Wait for `Application startup complete`. The first start takes a minute or two while it builds the search index.

### A6. Share the link

1. Open the **Ports** tab, next to Terminal.
2. Right-click port **8000** → **Port Visibility → Public**.
3. Copy the **Forwarded Address**. It looks like `https://<codespace-name>-8000.app.github.dev`.
4. Open it in a new tab and log in with `admin` and your `APP_PASSWORD`. Then go to **Settings → Test connection** and try **Run demo**.

If the login prompt doesn't work through that link, set the port back to **Private**. Then only you can open it (signed in to GitHub), which is still fine for presenting from your own laptop.

### Each later demo

1. Open GitHub → **Code → Codespaces** → click your existing codespace. Your installs, `.env` and data are still there.
2. In the terminal: `.venv/bin/python -m uvicorn backend.api:app --host 0.0.0.0 --port 8000`
3. Set port 8000 to **Public** again. It goes back to private on every restart.
4. When you're done: **Code → Codespaces → ⋯ → Stop codespace**, so it stops using your free hours.

**Free-hours notes:**
- Unused codespaces are deleted automatically after a period of inactivity (30 days by default), so open it now and then.
- GitHub emails you at 75%, 90% and 100% of your monthly free usage.
- With the free [GitHub Student Developer Pack](https://education.github.com/pack), your account gets GitHub Pro, which raises the quota to 180 core-hours/month.

---

## Option B: Azure for Students (always-on server)

### B1. Activate the free credit

Go to <https://azure.microsoft.com/free/students> → **Start free** → sign in and verify with your **college email**. No card is asked for. You get **$100 credit** for 12 months.

When the credit runs out, Azure simply disables the subscription. Since there's no card on file, you can't be charged.

### B2. Create the virtual machine

In the [Azure portal](https://portal.azure.com): **Virtual machines → Create → Azure virtual machine**.

| Field | Value |
|---|---|
| Subscription | **Azure for Students** |
| Resource group | Create new: `copilot-rg` |
| Virtual machine name | `copilot-vm` |
| Region | One close to you. If a size isn't allowed or available, try another region. |
| Image | **Ubuntu Server 24.04 LTS – x64 Gen2** |
| Size | **Standard_B2s** (2 vCPU, 4 GiB RAM). The portal shows its monthly cost. |
| Authentication type | **SSH public key** |
| Username | `azureuser` |
| SSH public key source | **Generate new key pair** |
| Public inbound ports | **Allow selected ports**: **SSH (22), HTTP (80), HTTPS (443)** |

Click **Review + create → Create**, then **Download private key and create resource**. Save the `.pem` file, for example to `C:\Users\<you>\.ssh\copilot-vm.pem`.

### B3. Get a free web address

Open the VM's **Overview** page → next to **DNS name**, click **Not configured** → enter a **DNS name label** such as `mycopilot` → **Save**.

Your site's address is now `mycopilot.<region>.cloudapp.azure.com`. It's shown on the Overview page once saved.

### B4. Connect

From PowerShell on your PC:

```powershell
ssh -i C:\Users\<you>\.ssh\copilot-vm.pem azureuser@<public-ip>
```

If SSH complains that the key's permissions are too open, run this first:

```powershell
icacls C:\Users\<you>\.ssh\copilot-vm.pem /inheritance:r /grant:r "$($env:USERNAME):R"
```

### B5. Install and run the app

Follow **[DEPLOYMENT.md](DEPLOYMENT.md) from step 2**, with these Azure differences:

- **Step 2:** run only the `apt` lines. **Skip the `iptables` lines**, which are Oracle-specific; Azure already opened ports 80/443 in B2. Ignore the sslip.io part too, because you have your own address from B3.
- **Step 6:** the ARM `torch` workaround isn't needed. Azure's B2s is a regular x64 machine.
- **Steps 11–12:** where the guide says the `ubuntu` user, you're `azureuser`.
- **Step 12:** in the Caddyfile, use your `mycopilot.<region>.cloudapp.azure.com` address instead of `<public-ip>.sslip.io`.

Everything else (app user, `.env`, systemd service, Caddy with password, backups) is the same.

### Making the credit last

- When nobody needs the site, open the VM in the portal and click **Stop**. A stopped (deallocated) VM doesn't use credit for compute. Click **Start** before your next demo. The DNS address stays the same.
- The disk and public IP still use a little credit while stopped.
- To check how much credit is left, look at your **Azure for Students** subscription in the portal.
