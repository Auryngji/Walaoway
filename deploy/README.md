# Self-hosting Walaoway

This folder runs everything on one machine:

```
data.gov.my  →  worker  →  public files  →  Caddy  →  phones
```

The worker is the only thing that talks to `api.data.gov.my`. Map tiles come
from your own tile server.

## What each container does

| Container | Job |
| --- | --- |
| Caddy (`web`) | Serves the app, the worker's files at `/data/v1/`, and map tiles |
| PMTiles (`tiles`) | Serves vector map tiles |
| Worker (`worker`) | Polls data.gov.my within its limit, learns travel times, predicts arrivals, writes the files phones read. See [`worker/README.md`](../worker/README.md) |

## Requirements

The deployment targets Ubuntu 24.04 LTS or WSL 2. Install Docker (with Compose v2),
curl and Python 3 (`md5sum` comes with coreutils):

```bash
sudo apt update
sudo apt install -y docker.io docker-compose-v2 curl python3
```

There is no fixed server size. The map build needs space for the downloaded
source, the new release, and any older releases you keep. As a rough guide: about 2 GB of downloads, a few GB of
free disk, and about 8 GB of RAM for Planetiler's default 6 GB heap (lower it
with `PLANETILER_HEAP`); expect 5–30 minutes. Check with `free -h` and
`df -h` before building. Without Docker, `python3 scripts/dev.py` gives a quick
local preview instead (see the main README). The worker needs little: tens of megabytes of
raw positions a day, kept 60 days, and a database that levels off.

## Build the map data

Run this from the repository root:

```bash
bash deploy/build-data.sh
```

The source extract includes Malaysia, Singapore, and Brunei because that is
the available OpenStreetMap download.

These environment variables change the build scope:

```bash
REGION=asia/malaysia-singapore-brunei
PLANETILER_HEAP=6g
```

## Settings

Copy the example and fill it in:

```bash
cp deploy/.env.example deploy/.env
```

| Setting | What it does |
| --- | --- |
| `SITE_ADDRESS` | your domain, e.g. `bus.example.com`; Caddy gets HTTPS for it |
| `WALAOWAY_HEARTBEAT_URL` | optional: called every 5 minutes, for an uptime monitor (below) |
| `WALAOWAY_BACKUP_COMMAND` | optional: runs after each nightly backup (below) |

## Run it

```bash
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d
```

Caddy obtains and renews HTTPS certificates automatically once the domain
points to the server and ports 80 and 443 are open. Locally, leave
`SITE_ADDRESS` out and open <http://localhost>.

## Check it

```bash
curl http://localhost/basemap/style.json
curl http://localhost/data/v1/status.json
```

`status.json` names each feed's state (`live`, `degraded`, `down`,
`off_hours`) and is rewritten after every poll; its `generated_at` should
never be more than a few minutes old. Logs:

```bash
docker compose -f deploy/compose.yaml logs -f worker
```

## Switching over from the recorder

Servers that ran the old `recorder` container: its data is in
`deploy/data/predict/`, and the worker carries it over once.

```bash
git pull

# The recorder is no longer in compose.yaml; --remove-orphans stops it, so it
# never polls alongside the worker from the same address.
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d --remove-orphans

# Wait for three "timetable updated" lines (about a minute), then Ctrl-C.
docker compose -f deploy/compose.yaml logs -f worker

# Carry the recorder's samples over, with the worker stopped.
docker compose -f deploy/compose.yaml stop worker
docker compose -f deploy/compose.yaml run --rm worker \
  python -m worker.migrate /recorder/samples.json --segments /recorder/segments.json --dry-run
docker compose -f deploy/compose.yaml run --rm worker \
  python -m worker.migrate /recorder/samples.json --segments /recorder/segments.json
docker compose -f deploy/compose.yaml start worker
```

The dry run prints what would be carried over and writes nothing. The real
run refuses to run twice; its report is kept in
`deploy/data/worker/archive/`. `deploy/data/predict/` can be deleted after.

## Monitoring

The worker can call a URL every five minutes: the "heartbeat" or "push"
check most uptime services offer (Healthchecks.io, Better Stack, Uptime Kuma,
among others). Create one that alerts after about 15 minutes of silence and
put its URL in `WALAOWAY_HEARTBEAT_URL`. Silence means the worker has stopped;
whether each feed has data is in `status.json`.

## Backups

Every night at 03:30 the worker writes a checked copy of its database to
`deploy/data/worker/backups/walaoway-YYYY-MM-DD.sqlite3` and keeps the newest
fourteen.

To keep copies off the server, either:

- copy that folder from the host on a schedule (cron with `rclone`, `rsync`
  or `scp`), which needs nothing from the containers; or
- set `WALAOWAY_BACKUP_COMMAND`, which runs inside the worker container after
  each backup with `WALAOWAY_BACKUP_FILE` set to its path. That container has
  Python and BusyBox, not `rclone`.

To restore, stop the worker and follow "Restoring from a backup" in
[`worker/README.md`](../worker/README.md), running the commands with
`docker compose -f deploy/compose.yaml run --rm worker ...` and paths under
`/data/`.

## Update the map data

Run `build-data.sh` again. It writes a new `deploy/data/current` folder only
after every build step succeeds. The previous folder moves into
`deploy/data/releases`. Recreate the containers so their bind mounts follow
the new link:

```bash
docker compose -f deploy/compose.yaml up -d --force-recreate
```

Old releases stay in `deploy/data/releases` until you remove them.

## External connections

Only the worker talks to `api.data.gov.my`, and it keeps to one budget of four
requests a minute for this server. Browsers talk to this server alone: the
app, its map tiles and the bus files all come from it.
