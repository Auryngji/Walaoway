# The worker

One Python process that sits between data.gov.my and the app. It polls the
live feeds and timetables inside the upstream limit of four requests a
minute, keeps the last good answer for each feed, works out whether each feed
is live, degraded, down or simply off hours, learns how long buses take
between stops, places every bus on its route, works out arrival times, and
writes the small static files the phones read.

Standard library only. Python 3.12 or newer.

```bash
python3 -m worker                     # from the repository root; writes to ./data
python3 -m unittest discover -s worker/tests -t .
```

| Variable | Default | What it sets |
| --- | --- | --- |
| `WALAOWAY_CONFIG` | `config/walaoway.json` | regions, feeds and every tunable |
| `WALAOWAY_DATA_DIR` | `data` | where everything below is written |
| `WALAOWAY_LOG_LEVEL` | `INFO` | `DEBUG` shows every poll |
| `WALAOWAY_HEARTBEAT_URL` | unset | called every 5 minutes, for an uptime monitor |
| `WALAOWAY_BACKUP_COMMAND` | unset | copies each nightly backup off the server |

Run one worker per address: anything else polling data.gov.my from the same
address shares, and overspends, the same four requests a minute. The worker
replaces the old recorder; `deploy/README.md` has the switch-over.

## What it writes

| Path under the data dir | What it is |
| --- | --- |
| `walaoway.sqlite3` | poll log, learned travel times, medians, uptime |
| `raw/{feed}/{YYYY-MM-DD}.ndjson.gz` | every position that changed, kept 60 days |
| `static/{feed}.zip` | the last good timetable of each feed |
| `public/v1/` | the files the phones read (below) |
| `backups/walaoway-{YYYY-MM-DD}.sqlite3` | nightly database copies, newest 14 kept |
| `archive/recorder-{time}/` | the old recorder's files and the migration report |

## When it does what

| When | What |
| --- | --- |
| every 60 s per feed, staggered | live poll; every 3 min for a feed that is down or off hours |
| after a failed poll | retries at 5, 10 and 20 s, while the budget has room |
| at start if older than 20 h, then 04:00 | timetable download |
| hourly | medians for segments that gained samples; feed uptime summary |
| 03:30 | all medians recomputed, old samples pruned, database backed up |

## The files the phones read

Everything under `public/v1/`, rewritten after every poll of a feed, each
file written whole and renamed into place. Times are epoch seconds.

| File | What it holds | Changes |
| --- | --- | --- |
| `status.json` | each feed's state (`live`, `degraded`, `down`, `off_hours`), reason, last success, bus count | every poll: the heartbeat |
| `regions.json` | regions, their routes and directions, attribution, display settings | when a timetable changes |
| `static/{hash}.json` | one direction's line and stops | never: the name is its content's hash |
| `{region}/summary.json` | per route: live bus count, whether it shows the timetable, whether the timetable lacks it | every poll |
| `{region}/routes/{route}.json` | one route's buses and every stop's arrivals | every poll |

A route file:

```json
{
  "generated_at": 1790740800, "feed_state": "live",
  "attribution": "Data: Prasarana via data.gov.my (CC BY 4.0)",
  "route": {"id": "30000001", "code": "101", "name": "", "feed": "rapid-bus-penang"},
  "directions": [{
    "direction_id": "1", "headsign": "...", "destination": "Terminal B Weld Quay",
    "geometry": "static/5f0c2e...json",
    "vehicles": [{"id": "PLL7194", "plate": "PLL7194", "lat": 5.47, "lon": 100.25, "bearing": 101,
                  "dist_along_m": 1871.0, "speed_mps": 11.0, "data_age_s": 53, "matched_by": "trip"}],
    "stops": [{"stop_id": "12002114", "name": "Tropical Spice Garden",
               "eta": [{"vehicle_id": "PLL7194", "minutes": 2, "type": "live", "basis": "speed"}]}]
  }],
  "unplaced_vehicles": []
}
```

- `basis` says what an arrival rests on: `learned` (medians of this network's
  own buses), `speed` (the bus's reported speed), `fallback` (19 km/h),
  `timetable` (the next scheduled departure) or `headway`, which carries
  `headway_min` instead of `minutes` for timetables that only give a
  frequency (Rapid KL).
- `type` is `live` for a bus on the road, `scheduled` when the timetable
  stands in because the feed is down or degraded and no bus is placed.
- `data_age_s` is how old the position was when the file was written; add the
  time since `generated_at`. Buses fade by `display.fade_half_life_s` and are
  dropped after `display.hide_after_s`.
- `dist_along_m` places a bus on the direction's line for animation, with
  `speed_mps` measured along it. A bus off its line has `null` there and is
  drawn where it is.
- Buses on routes the timetable does not have (some Penang `T…B` routes on
  29 Sep 2026) get a file named `unlisted-{code}.json` with no directions,
  only `unplaced_vehicles`.

## Measuring the arrival times

```bash
python -m worker.replay 2026-09-30 --out replay-2026-09-30.json
```

Replays a recorded day from `raw/` through the same matching and prediction,
and scores every arrival a board would have shown against when that bus
passed the stop. See `worker/replay.py` for the strategies compared and what
each number means.

## Backups

Each night's copy is a single self-contained SQLite file, checked with
`PRAGMA integrity_check` before it replaces anything.

To copy backups off the server, set `WALAOWAY_BACKUP_COMMAND` to any shell
command. It runs after each backup with `WALAOWAY_BACKUP_FILE` set to the new
file's path, for example:

```bash
WALAOWAY_BACKUP_COMMAND='rclone copy "$WALAOWAY_BACKUP_FILE" remote:walaoway-backups'
```

A failure is logged and does not stop the worker. The destination and its
credentials belong in the server's environment, not in this repository.

## Restoring from a backup

1. Stop the worker.
2. Check the backup, then put it in place:

   ```bash
   python -m worker.backup check data/backups/walaoway-2026-09-29.sqlite3
   python -m worker.backup restore data/backups/walaoway-2026-09-29.sqlite3
   ```

   The current database and its `-wal` and `-shm` files are moved aside to
   `walaoway.sqlite3.before-restore-{time}`, not deleted.
3. Start the worker. It carries on from the restored state; anything learned
   since the backup is gone, and the timetables and raw files on disk are
   untouched.

To rebuild a lost server: install the stack, copy the newest backup to
`data/backups/`, restore it as above, and start the worker. It fetches the
timetables itself on first start.

## Moving the old recorder's data

Once, with the worker stopped, after the worker has fetched the timetables
at least once (or with `--timetables` pointing at a folder of `<feed>.zip`):

```bash
python -m worker.migrate migration/samples.json --segments migration/segments.json --dry-run
python -m worker.migrate migration/samples.json --segments migration/segments.json
```

The dry run prints the report and writes nothing. The real run stores the
samples, recomputes the medians, archives the input files with the report, and
refuses to run a second time. Samples it cannot place on today's stops are
counted in the report and left behind; see `worker/migrate.py` for why.
