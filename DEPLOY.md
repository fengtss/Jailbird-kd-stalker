# Deploying the bot (run it 24/7 while you're offline)

The bot just needs an always-on machine with internet. It's plain Python +
SQLite, so it runs anywhere. Below are the common options, easiest first.

> **Host sizing:** OCR briefly spikes RAM (up to ~2–4 GB during a screenshot)
> and uses all CPU cores for ~8–30 s per image. Pick a host with **≥ 2 GB RAM
> (4 GB comfortable)**. Only one image is processed at a time, so bursts queue.
> A CPU-only host is fine; GPU acceleration needs an NVIDIA/CUDA host.

---

## Option A — A cheap VPS with Docker (recommended)

Providers: Hetzner (cheapest, ~€4/mo for 4 GB), DigitalOcean, Linode, Vultr.

1. Create an Ubuntu VPS and install Docker
   (`curl -fsSL https://get.docker.com | sh`).
2. Copy the project folder to the server (e.g. with `scp`, **excluding**
   `.venv/`), or `git clone` it.
3. Create `.env` on the server (copy `.env.example`, fill in `DISCORD_TOKEN`
   and `SCRIM_CHANNEL_ID`). **For Docker, set `DATABASE_PATH=data/scrims.db`**
   so the database lands in the mounted volume and survives rebuilds. (The
   default `scrims.db` would live inside the container and be lost on rebuild.)
4. Start it:
   ```bash
   docker compose up -d --build
   docker compose logs -f          # watch startup; Ctrl-C to stop watching
   ```
That's it. `restart: unless-stopped` brings it back after crashes and reboots.
The database lives in `./data/scrims.db` on the host and survives rebuilds.

Update later with:
```bash
git pull            # or re-copy files
docker compose up -d --build
```

## Option B — A VPS without Docker (systemd)

1. Copy the project to `/opt/jailbird-scrim-bot`.
2. Build the venv and install deps (Python 3.12–3.14 recommended):
   ```bash
   cd /opt/jailbird-scrim-bot
   python3 -m venv .venv          # or python3.14 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. Create `.env` with your token + channel id.
4. Install the service (see `deploy/jailbird-bot.service` for details):
   ```bash
   sudo useradd -r -s /usr/sbin/nologin jailbird
   sudo chown -R jailbird:jailbird /opt/jailbird-scrim-bot
   sudo cp deploy/jailbird-bot.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now jailbird-bot
   journalctl -u jailbird-bot -f
   ```

## Option C — An always-on machine at home

An old laptop / mini-PC running 24/7 works well (your gaming PC would too, but
then it has to stay on). Follow Option A (Docker) or Option B (systemd on Linux;
on Windows just run `python bot.py` at startup via Task Scheduler). Avoid a
Raspberry Pi — PyTorch OCR is very slow on it (~30–60 s+ per image).

## Managed platforms (Railway / Fly.io / Render)

These work but aren't free for this workload: the PyTorch image is large and
needs ≥ 1–2 GB RAM, so you'll be on a paid tier. Point them at the `Dockerfile`,
set the env vars in their dashboard, and add a persistent volume mounted at
`/app/data` for the database.

---

## Migrating your existing stats

The whole database is the single file `scrims.db` (plus `-wal`/`-shm` siblings
if present). To carry stats over, copy `scrims.db` to the new host into the
`data/` folder (Docker) or the app dir (systemd). To start fresh, just don't
copy it — the schema is created automatically on first run.

## Before going live

- **Reset the bot token** (it was shared in plaintext) in the Discord Developer
  Portal and put the new value in the server's `.env`.
- Make sure the bot is invited to your server with the `bot` and
  `applications.commands` scopes and can read/send/react/embed in the scrim
  channel.
- Never commit `.env` (already in `.gitignore`).
