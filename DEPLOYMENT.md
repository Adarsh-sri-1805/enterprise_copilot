# Deployment Guide (zero cost)

> **Superseded.** The recommended free deployment is now **Vercel + Render + TiDB Cloud + Qdrant Cloud + Gemini**: see [RENDER_VERCEL_DEPLOYMENT.md](RENDER_VERCEL_DEPLOYMENT.md).
> This guide predates the switch from sentence-transformers/FAISS to Gemini embeddings + Qdrant. Steps that install `torch`, pass `--index https://download.pytorch.org/whl/cpu`, or pre-download the MiniLM model are no longer needed: `pip install -r requirements.txt` is enough, and embeddings use your `GEMINI_API_KEY`. Put configuration in the root `.env` (see `.env.example`).

This guide puts the app on a free Oracle Cloud server (Ubuntu 24.04), behind HTTPS and a password, at no cost. At the end you open `https://<your-server-ip>.sslip.io` in a browser, log in, and use the app the same way you do locally.

```
Browser ──HTTPS──▶ Caddy (HTTPS + password)
                     ├── /api/*  ──▶ FastAPI backend (127.0.0.1:8000, systemd service)
                     └── other   ──▶ built frontend files (frontend/dist)
```

| Part | Free option used |
|---|---|
| Server | Oracle Cloud **Always Free** Arm VM (Ampere A1) |
| Domain + HTTPS | `sslip.io` hostname + Caddy's automatic Let's Encrypt certificate |
| AI | Gemini API **free tier** |

## Read this first

- **Why Oracle?** It's the only free host that fits this app. The app needs 1.5–2 GB of RAM for PyTorch, a persistent disk for SQLite and the search index, and a process that stays running. Hugging Face Docker Spaces now need a paid plan. Render, Koyeb and similar free tiers give about 512 MB of RAM, which is too little. Serverless hosts like Vercel can't run it.
- **The app has no login of its own.** Without the password in step 12, anyone who finds the URL can read your data, change the AI settings and use up your Gemini quota. Don't skip that step.
- **Put API keys in `.env`, not on the Settings page.** Keys typed into Settings disappear when the backend restarts.
- **Run exactly one backend process.** The work queue lives in memory, so don't add `--workers` or run several copies.

## Staying at zero cost

- **Oracle:** sign-up needs a credit or debit card for identity verification. You aren't charged as long as you only create resources marked **"Always Free-eligible"**. Don't upgrade the account to Pay As You Go unless you mean to.
- **Free-tier limits:** since August 2026, the free Arm allowance is **2 OCPUs and 12 GB of RAM in total**. Instances above that get disabled, so stay within it.
- **Idle reclaim:** Oracle may reclaim an Arm VM if its CPU, network **and** memory use all stay under 20% for 7 days. This guide uses **1 OCPU / 6 GB**, so the app's normal memory use should keep it above the memory threshold. Oracle emails before reclaiming anything.
- **Gemini:** use an API key from a Google Cloud project with **no billing account attached**. Then it can only use the free tier: going over the limit returns errors instead of charges.
- **Sign in to Oracle now and then.** Oracle may close free accounts that look abandoned.

## What you need

- An Oracle Cloud account: sign up at <https://www.oracle.com/cloud/free/>.
- Your Gemini API key and model ID.
- SSH, which is built into Windows 10/11 PowerShell.

---

## 1. Create the free server

1. When you sign up, pick a **home region** close to you. You can't change it later, and free resources only run there.
2. In the Oracle console, go to **Compute → Instances → Create instance**.
3. **Image:** choose **Canonical Ubuntu 24.04**.
4. **Shape:** click **Change shape → Ampere → VM.Standard.A1.Flex**. Set **1 OCPU** and **6 GB** memory, and check that it shows **"Always Free-eligible"**.
5. **Networking:** keep "Create new virtual cloud network" with a **public subnet**, and make sure **Assign a public IPv4 address** is on.
6. **SSH keys:** choose **Generate a key pair for me**, then **download the private key**. Save it somewhere safe, such as `C:\Users\<you>\.ssh\oracle.key`.
7. **Boot volume:** keep the default size. Up to 200 GB is free.
8. Click **Create**, wait until it says **Running**, and copy the **Public IP address**.

If you get **"Out of capacity for shape VM.Standard.A1.Flex"**, try a different **Availability domain** on the same page, or try again later. Free Arm capacity is often full in busy regions.

## 2. Open ports 80 and 443

Oracle blocks web traffic in two places, and both need opening.

**a) Oracle's cloud firewall (in the console):**
**Networking → Virtual cloud networks →** your VCN **→ Security Lists → Default Security List → Add Ingress Rules.** Add two rules:

| Source CIDR | IP Protocol | Destination Port |
|---|---|---|
| `0.0.0.0/0` | TCP | `80` |
| `0.0.0.0/0` | TCP | `443` |

**b) The server's own firewall:** SSH in first. Oracle's Ubuntu user is `ubuntu`.

```powershell
ssh -i C:\Users\<you>\.ssh\oracle.key ubuntu@<public-ip>
```

Then on the server:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y git curl build-essential sqlite3

# Oracle's Ubuntu images block everything except SSH with iptables.
# Don't use ufw on Oracle; add the rules like this instead:
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

Port 8000 stays closed. The backend only listens on `127.0.0.1`, and Caddy forwards traffic to it.

**Your free domain:** your site's address is `<public-ip>.sslip.io`. For example, if your IP is `140.238.10.20`, the address is `140.238.10.20.sslip.io`. sslip.io points that name to your IP automatically, so you don't need to register or set up anything.

## 3. Install Node.js 22 (to build the frontend)

```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs
node --version   # should print v22.12 or newer
```

## 4. Create an app user and folder

The app runs as its own user, not as root.

```bash
sudo adduser --disabled-password --gecos "" copilot
sudo mkdir /opt/enterprise_copilot
sudo chown copilot:copilot /opt/enterprise_copilot
```

## 5. Download the code

Switch to the app user. Steps 5–10 all run as `copilot`.

```bash
sudo -iu copilot
git clone https://github.com/Adarsh-sri-1805/enterprise_copilot /opt/enterprise_copilot
cd /opt/enterprise_copilot
```

If the repo is private, Git asks for a username and password. Use your GitHub username, and a [fine-grained personal access token](https://github.com/settings/personal-access-tokens) with read-only **Contents** access as the password.

## 6. Install Python and the backend dependencies

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source ~/.local/bin/env

uv python install 3.12
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python \
  --index https://download.pytorch.org/whl/cpu \
  --index-strategy unsafe-best-match \
  -r requirements.txt
```

This downloads about 1–2 GB (mostly PyTorch). It can take 10–20 minutes on a 1-OCPU server.

**If the install fails on `torch==2.10.0+cpu`:** the server uses an Arm processor, and the `+cpu` version tag may not exist for Arm. Install from a copy of the requirements without the tag, so `requirements.txt` itself stays unchanged and `git pull` keeps working:

```bash
sed 's/+cpu//' requirements.txt > /tmp/requirements-arm.txt
uv pip install --python .venv/bin/python \
  --index https://download.pytorch.org/whl/cpu \
  --index-strategy unsafe-best-match \
  -r /tmp/requirements-arm.txt
```

## 7. Create the `.env` file

`.env` isn't in Git, so create it on the server:

```bash
cp .env.example .env
nano .env
```

Set these three lines and save (Ctrl+O, Enter, Ctrl+X):

```
COPILOT_PROVIDER=gemini
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=your-key-here
```

Then make it readable only by the app user:

```bash
chmod 600 .env
```

## 8. Download the search model ahead of time

The backend downloads this model on first use anyway. Doing it now makes the first start faster and surfaces download problems early.

```bash
.venv/bin/python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"
```

## 9. Test the backend by hand

```bash
.venv/bin/python -m uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

Wait for `Application startup complete`. The first start also creates the database in `runtime/` and loads the demo data. Then open a **second SSH window** (same `ssh` command as in step 2) and run:

```bash
curl http://127.0.0.1:8000/api/settings
# expect: "provider":"gemini" ... "configured":{"gemini":true,...}

curl -X POST http://127.0.0.1:8000/api/settings/test \
  -H "Content-Type: application/json" \
  -d '{"provider":"gemini","model":"gemini-3.5-flash-lite"}'
# expect: {"connected":true}
```

If both look right, go back to the first window and stop the backend with **Ctrl+C**.

## 10. Build the frontend

```bash
cd /opt/enterprise_copilot/frontend
npm ci
npm run build
```

This creates `frontend/dist/`, the static files Caddy will serve. Then leave the app user:

```bash
exit
```

## 11. Run the backend as a service

As the `ubuntu` user, create the service file:

```bash
sudo nano /etc/systemd/system/copilot.service
```

Paste this in:

```ini
[Unit]
Description=Enterprise IT Copilot backend
After=network-online.target
Wants=network-online.target

[Service]
User=copilot
Group=copilot
WorkingDirectory=/opt/enterprise_copilot
# Keep exactly one worker: investigations run in this process's memory.
ExecStart=/opt/enterprise_copilot/.venv/bin/python -m uvicorn backend.api:app --host 127.0.0.1 --port 8000 --workers 1
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Start it, and set it to start automatically on boot:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now copilot
sudo systemctl status copilot      # should say "active (running)"
```

To follow the logs live: `sudo journalctl -u copilot -f`

## 12. Set up HTTPS and the password with Caddy

Install Caddy from its official repository (gets the current version):

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

If these commands fail, follow the current steps at <https://caddyserver.com/docs/install>.

Create a password hash. The command asks for the password you want to use, then prints a hash starting with `$2a$`:

```bash
caddy hash-password
```

Open the Caddy config:

```bash
sudo nano /etc/caddy/Caddyfile
```

Replace everything in it with this. Put in your IP, and paste the hash where shown:

```caddy
<public-ip>.sslip.io {
    basic_auth {
        admin PASTE_THE_HASH_HERE
    }

    # Backend API, including the live investigation stream.
    # No compression here, so live updates aren't held back.
    handle /api/* {
        reverse_proxy 127.0.0.1:8000
    }

    # Built frontend
    handle {
        root * /opt/enterprise_copilot/frontend/dist
        encode gzip
        file_server
    }
}
```

Check the config and apply it:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy gets a free HTTPS certificate from Let's Encrypt automatically on the first visit. This needs ports 80 and 443 open in **both** places from step 2.

## 13. Check that it works

1. Open `https://<public-ip>.sslip.io`. The browser asks for a username and password. Use `admin` and the password from step 12.
2. Go to **Settings**. It should show Gemini with your model, and **Test connection** should succeed.
3. Click **Run demo** → **Upgrade blocked**. The investigation timeline should fill in stage by stage and end with a recommendation to upgrade the VPN client.
4. Open an incident and click **Download PDF report** to check downloads.

If all four work, the deployment is done.

---

## Updating to a new version

Push your changes to GitHub, then on the server:

```bash
sudo -iu copilot
cd /opt/enterprise_copilot
git pull

# Only if requirements.txt changed (use /tmp/requirements-arm.txt instead if you needed it in step 6):
uv pip install --python .venv/bin/python --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match -r requirements.txt

cd frontend && npm ci && npm run build
exit

sudo systemctl restart copilot
```

Restarting stops any investigation that's running. You can click **Retry** on it afterwards.

## Backups

All your data (incidents, conversations, uploaded documents and logs, tickets) is in one file: `runtime/workbench.sqlite3`. The search index in `runtime/vector-index` can be rebuilt from the Knowledge Base, so it doesn't need a backup.

To set up a daily backup at 2 AM that keeps the last 14 days:

```bash
sudo -iu copilot
mkdir -p ~/backups
crontab -e
```

Add these two lines:

```cron
0 2 * * * sqlite3 /opt/enterprise_copilot/runtime/workbench.sqlite3 ".backup '/home/copilot/backups/workbench-$(date +\%F).sqlite3'"
30 2 * * * find /home/copilot/backups -name 'workbench-*.sqlite3' -mtime +14 -delete
```

Every so often, copy a backup to your own computer, so you can still recover if Oracle reclaims or disables the server. Run this from PowerShell on your PC:

```powershell
scp -i C:\Users\<you>\.ssh\oracle.key ubuntu@<public-ip>:/home/copilot/backups/* .
```

(If `scp` is denied, first run `sudo chmod 755 /home/copilot /home/copilot/backups` on the server.)

**To restore a backup:** stop the service (`sudo systemctl stop copilot`) and copy the backup over `runtime/workbench.sqlite3`. Delete any `workbench.sqlite3-wal` and `-shm` files next to it, then start the service again.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| **"Out of capacity" when creating the VM** | Free Arm capacity in your region is full. Try another availability domain, or retry at a different time of day. |
| **SSH on Windows says the key permissions are too open** | In PowerShell: `icacls C:\Users\<you>\.ssh\oracle.key /inheritance:r /grant:r "$($env:USERNAME):R"` |
| **Site doesn't load at all (connection times out)** | Port 80/443 is still closed. Check the Security List rules **and** the `iptables` rules from step 2. |
| **502 Bad Gateway** | The backend isn't running. Check `sudo systemctl status copilot` and `sudo journalctl -u copilot -n 100`. |
| **"Configure Gemini or Groq with a model and API key in Settings"** | Settings was saved with an empty Model field, which overrides `.env`. Enter the model on the Settings page and save. |
| **Timeline stays on "Queued"** | Check the backend logs for Gemini errors (invalid key, free-tier rate limit). Also make sure the `/api/*` block in the Caddyfile has no `encode` line, because compression delays live updates. |
| **Gemini says rate limit reached** | You've hit the free tier's limit. Wait and retry. The limit resets over time. |
| **Backend keeps restarting, logs say `Killed`** | The server ran out of memory. Edit the instance and raise memory (stay within 12 GB total), or add swap: `sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile` (add `/swapfile none swap sw 0 0` to `/etc/fstab` to keep it after reboot). |
| **Browser shows a certificate error** | Caddy couldn't get a certificate. Usually ports 80/443 are blocked. Check with `sudo journalctl -u caddy -n 50`. |
| **Email from Oracle about an idle instance** | Oracle plans to reclaim the VM. Make sure the app is running, and back up `runtime/workbench.sqlite3` to your PC. |
| **First start is slow** | The backend is building the search index and loading the model. Later starts are faster. |
| **Page loads but every request fails with 401** | The browser lost the saved password. Close all tabs for the site and log in again. |
