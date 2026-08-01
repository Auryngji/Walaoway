"""What the timetable promises, for when there are no live buses to go by.

Two kinds of promise, because data.gov.my publishes two kinds of timetable:

- exact times (MRT feeder, Penang): each trip's stop times are real clock
  times, so a stop's next departures can be read off;
- frequencies (Rapid KL): one template trip per pattern, run "every N minutes"
  between a start and an end time, with exact_times=0. The template's clock
  times are not promises, so all that can honestly be said is the headway.

Some trips in trips.txt have no stop times at all (6 in Rapid KL's on
29 Sep 2026); they contribute nothing rather than failing the rest.
"""

import bisect
import csv
import datetime
import io
import zipfile

from worker.timetable import DAY, _clock, local_date


def _rows(archive, name):
    with archive.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8-sig'))


class Schedule:
    def __init__(self, timetable, exact, windows, offset_s):
        self.timetable = timetable  # for which services run on a day
        self.exact = exact          # (route, direction) -> stop_id -> service -> sorted seconds
        self.windows = windows      # (route, direction) -> [(service, start_s, end_s, headway_s)]
        self.offset_s = offset_s

    @classmethod
    def read(cls, data, timetable, offset_s):
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = set(archive.namelist())

        trips = {row['trip_id']: (row['route_id'], row.get('direction_id') or '', row['service_id'])
                 for row in _rows(archive, 'trips.txt')}

        windows, templated = {}, set()
        if 'frequencies.txt' in names:
            for row in _rows(archive, 'frequencies.txt'):
                trip = trips.get(row['trip_id'])
                if not trip or not row.get('headway_secs'):
                    continue
                templated.add(row['trip_id'])
                windows.setdefault(trip[:2], []).append(
                    (trip[2], _clock(row['start_time']), _clock(row['end_time']), int(row['headway_secs'])))

        exact = {}
        for row in _rows(archive, 'stop_times.txt'):
            trip_id = row['trip_id']
            trip = trips.get(trip_id)
            when = row.get('arrival_time') or row.get('departure_time')
            if not trip or trip_id in templated or not when:
                continue
            (exact.setdefault(trip[:2], {}).setdefault(row['stop_id'], {})
                  .setdefault(trip[2], []).append(_clock(when)))
        for stops in exact.values():
            for services in stops.values():
                for times in services.values():
                    times.sort()

        return cls(timetable, exact, windows, offset_s)

    def _days(self, now):
        """(services running, local midnight) for today and yesterday, whose trips may run past 24:00."""
        today = local_date(now, self.offset_s)
        midnight = now - (int(now + self.offset_s) % DAY)
        for back in (0, 1):
            date = today - datetime.timedelta(days=back)
            yield self.timetable.services_on(date), midnight - back * DAY

    def next_arrivals(self, route_id, direction, stop_id, now, count=2, within_s=None):
        """The next `count` timetabled arrivals at a stop, as epoch seconds."""
        services = self.exact.get((route_id, direction), {}).get(stop_id)
        if not services:
            return []
        found = []
        for running, midnight in self._days(now):
            for service in running:
                times = services.get(service)
                if not times:
                    continue
                start = bisect.bisect_left(times, now - midnight)
                found.extend(midnight + t for t in times[start:start + count])
        found.sort()
        if within_s is not None:
            found = [t for t in found if t - now <= within_s]
        return found[:count]

    def headway(self, route_id, direction, now):
        """Seconds between buses if a frequency window covers now, else None."""
        best = None
        spans = self.windows.get((route_id, direction), [])
        if not spans:
            return None
        for running, midnight in self._days(now):
            t = now - midnight
            for service, start, end, headway in spans:
                if service in running and start <= t < end:
                    best = headway if best is None else min(best, headway)
        return best
