<p align="center">
  <img src="assets/logo-lockup.svg" alt="Walaoway" width="330">
</p>

<p align="center">
  <b>A self-hosted live bus map for Kuala Lumpur and Penang.</b><br>
  Prasarana's Rapid Bus fleets on a black globe, with the stops each route
  calls at and its buses standing between them.
</p>

<p align="center">
  <img src="assets/demo.gif" alt="Walaoway: searching route 173 in Kuala Lumpur, the route lit in orange with its next stops" width="720">
</p>

<p align="center">
  <a href="https://github.com/Auryngji/Walaoway/actions/workflows/ci.yml"><img src="https://github.com/Auryngji/Walaoway/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/dependencies-0-brightgreen" alt="0 dependencies">
  <img src="https://img.shields.io/badge/build%20step-none-brightgreen" alt="no build step">
  <img src="https://img.shields.io/badge/node-%3E%3D18.8.0-blue" alt="Node >= 18.8.0">
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license">
</p>

---

## Why this exists

Built this out of rage because the bus app wouldn't load. A few days later I
found out it was my Cloudflare 1.1.1.1 the whole time. Walao. But I'd already
started, so I finished it anyway. Still rough, feedback welcome.

---

## What it is

A live map of Prasarana's Rapid Bus fleets in the Klang Valley and Penang:
pick a bus number and see the stops it calls at, its buses standing between
them, and the minutes until the next one reaches each stop. One small Python
worker asks data.gov.my for everyone; phones only ever read its small files.

* **Live buses.** MRT feeder and Rapid Penang buses are live. Rapid KL's own
  live feed on data.gov.my has been empty since at least September 2026, so
  those routes show timetable frequencies and say so, rather than looking dead.
* **One server does the asking.** data.gov.my allows four requests a minute. The
  worker spends them once for everybody, learns how long buses really take
  between stops, and writes small JSON files.
* **Opens where the buses are.** A tilted view of Peninsular Malaysia,
  turning slowly until you touch it — or a flight to you, if the browser
  already knows where you are.
* **Greyscale, apart from what matters.** The map is grey; the routes and the
  buses are orange; nothing else competes with them.
* **No build step, no dependencies.** ES modules straight to the browser,
  Python's standard library on the server, MapLibre GL JS vendored.
* **Yours to host.** One Docker Compose stack runs the worker and serves the
  app, its bus files and its own map tiles.

---

## Quick start: local preview (no Docker)

You need **Python 3.12+**, **git**, and an internet connection. Nothing to install.

```bash
git clone https://github.com/Auryngji/Walaoway.git
cd Walaoway
python3 scripts/dev.py
```

Open <http://localhost:8000> (set `PORT=8080` to change the port). The script
starts the worker, which writes into `./data/` (git-ignored), and serves the
app with the worker's files at `/data/v1/`. Routes appear within a minute or
two, once the timetables have downloaded. Ctrl-C stops everything.

The preview has no self-built basemap: it draws greyscale
OpenStreetMap raster tiles straight from `tile.openstreetmap.org`. That is
fine for a look on your own machine; for anything public use option 2.

## Full self-host (Docker)

You need **Docker with Compose v2**, **curl**, **python3** and **md5sum**
(tested on Ubuntu 24.04 and WSL 2). Building the map is a one-off: roughly
2 GB of downloads (OpenStreetMap extract for Malaysia/Singapore/Brunei, water
polygons, Planetiler), a few GB of free disk, about 8 GB of RAM (Planetiler
gets a 6 GB heap; set `PLANETILER_HEAP` to change it), and 5–30 minutes
(about 5 minutes and 235 MB of tiles on a recent desktop).

> **Linux:** if `docker info` says *permission denied … docker.sock*, your
> user isn't in the `docker` group. Run `sudo usermod -aG docker $USER` and
> log out and back in (recommended), or put `sudo` in front of both
> `bash deploy/build-data.sh` and `docker compose …` (the map files are then
> owned by root).
> (Docker Desktop on Windows and macOS doesn't need this.)

```bash
cp deploy/.env.example deploy/.env           # required: settings (domain, ports)
bash deploy/build-data.sh                    # once: builds the map tiles into deploy/data/current
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d
```

Then open <http://localhost>, or this machine's IP from a phone on the same
network. It uses ports 80 and 443; if either is taken (by another web server or
Tailscale, say), set `HTTP_PORT` / `HTTPS_PORT` in `deploy/.env`. Check it with
`curl http://localhost/data/v1/status.json`. [deploy/README.md](deploy/README.md)
covers a real domain, monitoring, backups and updating the map.

Geolocation (the crosshair button) needs `localhost` or https. The map needs
**WebGL 2** (Chrome and Edge 56+, Firefox 51+, Safari 15+); there is no
fallback.

---

## Configuration

| What | Where |
| --- | --- |
| Feeds, regions, polling budget and every worker tunable | [`config/walaoway.json`](config/walaoway.json) |
| Worker environment (`WALAOWAY_CONFIG`, `WALAOWAY_DATA_DIR`, `WALAOWAY_LOG_LEVEL`, `WALAOWAY_HEARTBEAT_URL`, `WALAOWAY_BACKUP_COMMAND`) | [worker/README.md](worker/README.md) |
| Domain, uptime heartbeat, off-site backups for the Docker stack | [`deploy/.env.example`](deploy/.env.example) |
| Where the app reads its data and map, start view, refresh rate | [`js/config.js`](js/config.js) |

Run one worker per IP address: anything else polling data.gov.my from the same
address shares, and overspends, the same four requests a minute.

---

## Tests

Two suites, nothing to install for either:

```bash
npm test                                           # the app: node:test, Node 18.8.0+ (25 tests)
npm run test:coverage                              # the same, with Node's built-in coverage
python3 -m unittest discover -s worker/tests -t .  # the worker: Python 3.12+ (188 tests)
```

CI runs both on every push and pull request, plus `shellcheck` on
`deploy/*.sh` and a check that no dependency or CDN has crept in.

---

## Project layout

```
index.html, css/, js/   the app (js/lib/ is pure logic, unit tested in test/)
vendor/                 MapLibre GL JS, vendored (see vendor/README.md)
worker/                 the Python worker that polls data.gov.my and writes the files
config/walaoway.json    feeds, regions and worker settings
deploy/                 Docker Compose stack, Caddyfile, map build script
scripts/dev.py          local preview without Docker
```

---

## How it works

```
data.gov.my  →  worker  →  small files  →  the app
```

The worker is the only thing that talks to data.gov.my. It asks each live feed
once a minute, staggered, inside one budget of four requests a minute, and
fetches the timetables once a day. From those it puts every bus on its route
and direction, learns how long buses take between stops at each hour, works
out the minutes to every stop, and rewrites its small JSON files after each
poll. When a feed goes quiet it keeps serving the last good answer and says
which feed it is; for a direction with no live bus it falls back to the
timetable.

The app opens on the live buses. Type a bus number, pick which way it is
going, and you get the stops it calls at with its buses standing between them
and a wait beside each stop. It asks its own server every half minute, and
only while the tab is in front of you. If an answer does not come it keeps
what it has and says how old it is.

Which place you are looking at is not a question you are asked: the two Klang
Valley operators are merged into one region, and the region is taken from where
the map already is. One line of text says which is showing and offers the other.

Tap a route to draw its path and leave only its buses on the map; tap a bus and
its plate and speed appear beside the dot rather than back in the panel. The
plate is what you can check against the vehicle in front of you.
Routes that run both ways offer both, named by where they go rather than by a
direction number — and the buses turn with the line, so what is on screen is the
ones actually running the way you are looking at. Tap a stop on the map and the
list names it; press a stop in the list and the map flies down onto it.

A bus has moved a couple of hundred metres by the time it reports again.
Rather than invent the journey in between, the dot stays
where the bus said it was and dims as the sweep ages — full when a fresh fix
lands, faint by the time the next one is due. The brightness is how much to
trust the position; tap the bus, or read the stop list, for the exact age.

---

## Contributing

Pull requests are welcome. Three rules a change is held to: `js/lib/` stays
pure — no DOM, no network, no storage, so it can be unit tested as it is — new
logic arrives with tests, and adding a dependency is a discussion rather than a
commit, in the app and in the worker alike. CI enforces the last one for the
app, and would fail a lockfile too.

---

## Data sources and licences

* **Bus positions, routes and timetables:** [Prasarana Malaysia](https://www.myrapid.com.my/),
  published as [GTFS and GTFS-Realtime](https://developer.data.gov.my/realtime-api/gtfs-realtime)
  on [data.gov.my](https://data.gov.my/) under CC BY 4.0. The app shows this attribution.
* **Map data:** © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright),
  licensed ODbL. Tiles are built with [Planetiler](https://github.com/onthegomap/planetiler)
  in the [OpenMapTiles](https://openmaptiles.org/) schema, styled from OpenMapTiles'
  Dark Matter with Noto Sans fonts. The attribution on the map is a licence
  condition, not decoration; keep it.
* **Map rendering:** [MapLibre GL JS](https://maplibre.org/), 3-Clause BSD,
  vendored in `vendor/` with its licence header (details in [vendor/README.md](vendor/README.md)).

## Licence

Walaoway's own code is [MIT](LICENSE).

<p align="center">
  <sub>Built in Kuala Lumpur, for catching buses around it.</sub>
</p>
