# Atlas V1 – hosting on a VPS

The aim is one server that collects data every night, keeps the history, and serves the dashboard to the team,
so nobody has to run Atlas on a laptop again.

## What the server needs

| | Minimum | Better |
|---|---|---|
| OS | Ubuntu 22.04 / 24.04 (any Linux with Docker) | same |
| RAM | 2 GB | 4 GB (needed for `ATLAS_FUZZY_MODELS=1` or the Playwright audit) |
| Disk | 20 GB | 40 GB (bronze raw files grow every day) |
| CPU | 1 vCPU | 2 vCPU |
| Ports | 8000, or 80 + 443 for HTTPS | |

## 1. Install Docker (one time)

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker
```

## 2. Get the code and add the secrets

```bash
git clone <repo-url> atlas && cd atlas        # or: unzip Atlas_V1.zip && cd Atlas
cp .env.example .env
nano .env
```

**Why `.env` is not in the repo:** it holds the API keys and the dashboard password. A file with keys must never
go into git or a zip that is shared on a group, so every computer that runs Atlas makes its own `.env` from
`.env.example`. In `.env`, fill in:

- `CRUX_API_KEY`, `YOUTUBE_API_KEY` (and Twitch / PodcastIndex if you have them). The team's Google Cloud key goes here.
  Share it privately, never on the group.
- `ATLAS_LOGIN_USER` and `ATLAS_LOGIN_PASSWORD`. These are **required on a VPS**, otherwise anyone with the IP can open the dashboard.
- `ATLAS_CONTACT_EMAIL`. It is sent in every request's User-Agent.

## 3. Start

```bash
docker compose up -d --build
```

- `api`: dashboard and API at `http://<server-ip>:8000`. The browser asks for the login.
- `scheduler`: does the first full run right away (about 1 hour). After that it runs every day at `ATLAS_RUN_AT`
  (default 02:30 IST): collect → load → snapshot → integrity check → **publish**. The dashboard keeps showing
  the last published copy while a run is going on. A failed run never publishes, so yesterday's data stays live.

HTTPS with a domain: point the domain's A record at the server, set `ATLAS_DOMAIN=atlas.yourdomain.com` in
`.env`, then run `docker compose --profile https up -d`. Caddy gets the certificate on its own.

## 4. Daily checks (1 minute)

```bash
docker compose ps                                   # both services "running"
curl -u USER:PASS http://localhost:8000/api/health   # summary: latest week, published_at, sources with problems, share of properties with data
docker compose logs --tail 50 scheduler
docker compose exec api tail -n 40 data/logs/daily.log
```

Useful one-off commands, all run inside the container:

```bash
docker compose exec api python -m atlas status                 # sources, missing keys, last runs
docker compose exec api python -m atlas.scheduler --once       # run now (instead of waiting for 02:30)
docker compose exec api python -m atlas_storage.verify_seeds   # seed check -> data/seed_verification.csv
docker compose exec api python -m atlas_storage.db check       # broken-link check of the write DB
```

Identity review (Arya): open `http://<server>/review`. Fuzzy suggestions wait there, and nothing is merged until a person accepts.

## 5. Update to a new version

```bash
git pull && docker compose up -d --build
```

The data volume (`atlas_data`) is kept: DuckDB, bronze, silver, state and logs survive every update.

Backup: `docker run --rm -v atlas_atlas_data:/d -v $PWD:/b alpine tar czf /b/atlas_data_$(date +%F).tgz -C /d .`

## Without Docker

```bash
sudo useradd -m atlas && sudo mkdir -p /opt/atlas && sudo chown atlas /opt/atlas
# copy the repo to /opt/atlas, then as user atlas:
cd /opt/atlas && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && cp .env.example .env
sudo cp deploy/atlas-api.service deploy/atlas-scheduler.service /etc/systemd/system/
sudo systemctl enable --now atlas-api atlas-scheduler
```

Or skip the scheduler service and use cron: `30 2 * * * /opt/atlas/run_daily.sh`.

## Rules that stay on in production

- An honest User-Agent with a contact email, rate limits 10% under each platform's limit, robots.txt respected, and a host blocked after repeated 403/429.
- Blocked sources (Reddit, TikTok, X) and Google Play scraping (legal review) never run. Non-commercial sources
  (Cloudflare Radar) run only with `--allow-prototype`, which the scheduler never passes.
- The demo command (`python -m atlas demo`) writes **synthetic** data into `data_demo/` only. The VPS never
  uses it.
