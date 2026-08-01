"""The static timetables: kept on disk, and read for when each network runs.

An empty live feed at 2am is a quiet night; at 8am it is an outage. The only
honest way to tell them apart is the timetable itself, so each feed's service
hours for a given day are its earliest departure and latest arrival among the
trips that run that day.

Two shapes of timetable arrive from data.gov.my:

- exact times (MRT feeder, Penang): every departure is a row in stop_times;
- frequencies (Rapid KL): one template trip per pattern, run "every N minutes"
  between a start and end time, so the day runs from the first start to the
  last end plus one trip's length.

Service days use calendar.txt and calendar_dates.txt. When the timetable has
nothing running on a day (an expired calendar, a feed not yet downloaded), the
config's default hours stand in.
"""

import csv
import datetime
import io
import os
import zipfile

DAY = 86_400
WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday')
REQUIRED = ('trips.txt', 'stop_times.txt')


class TimetableError(ValueError):
    """The archive is not a usable GTFS timetable."""


def local_date(now, offset_s):
    return datetime.datetime.fromtimestamp(now + offset_s, datetime.timezone.utc).date()


def seconds_into_day(now, offset_s):
    return int(now + offset_s) % DAY


def next_local_time(now, at_s, offset_s):
    """The next moment after `now` that the local clock reads `at_s`."""
    midnight = now - seconds_into_day(now, offset_s)
    candidate = midnight + at_s
    return candidate if candidate > now else candidate + DAY


def _clock(text):
    """GTFS "H:MM:SS", where hours may pass 24 for trips after midnight."""
    hours, minutes, seconds = text.strip().split(':')
    return int(hours) * 3600 + int(minutes) * 60 + int(seconds)


def _rows(archive, name):
    with archive.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8-sig'))


class Timetable:
    """One feed's service days and the hours each service runs."""

    def __init__(self, service_hours, calendar, exceptions):
        self.service_hours = service_hours  # service_id -> (first_s, last_s)
        self.calendar = calendar            # service_id -> (weekday flags, start date, end date)
        self.exceptions = exceptions        # date -> {service_id: added?}

    @classmethod
    def read(cls, data):
        """From the bytes of a GTFS zip."""
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as err:
            raise TimetableError(f'not a zip: {err}') from err
        names = set(archive.namelist())
        missing = [name for name in REQUIRED if name not in names]
        if missing:
            raise TimetableError(f'missing {", ".join(missing)}')
        if 'calendar.txt' not in names and 'calendar_dates.txt' not in names:
            raise TimetableError('no calendar.txt or calendar_dates.txt')

        try:
            return cls._read(archive, names)
        except (KeyError, ValueError, csv.Error) as err:
            raise TimetableError(f'unreadable: {err}') from err

    @classmethod
    def _read(cls, archive, names):
        service_of = {row['trip_id']: row['service_id'] for row in _rows(archive, 'trips.txt')}

        first, last = {}, {}
        for row in _rows(archive, 'stop_times.txt'):
            trip = row['trip_id']
            leaves = row.get('departure_time') or row.get('arrival_time')
            arrives = row.get('arrival_time') or row.get('departure_time')
            if not leaves:
                continue
            leaves, arrives = _clock(leaves), _clock(arrives)
            if trip not in first or leaves < first[trip]:
                first[trip] = leaves
            if trip not in last or arrives > last[trip]:
                last[trip] = arrives

        # A frequency-based trip's stop times are a template: its day runs from
        # the first start to the last end, plus one run of the template.
        spans = {trip: (first[trip], last[trip]) for trip in first}
        if 'frequencies.txt' in names:
            runs = {}
            for row in _rows(archive, 'frequencies.txt'):
                trip = row['trip_id']
                start, end = _clock(row['start_time']), _clock(row['end_time'])
                held = runs.get(trip)
                runs[trip] = (min(start, held[0]), max(end, held[1])) if held else (start, end)
            for trip, (start, end) in runs.items():
                if trip in spans:
                    length = spans[trip][1] - spans[trip][0]
                    spans[trip] = (start, end + length)

        service_hours = {}
        for trip, (start, end) in spans.items():
            service = service_of.get(trip)
            if service is None:
                continue
            held = service_hours.get(service)
            service_hours[service] = (min(start, held[0]), max(end, held[1])) if held else (start, end)

        calendar = {}
        if 'calendar.txt' in names:
            for row in _rows(archive, 'calendar.txt'):
                calendar[row['service_id']] = (
                    tuple(row[day] == '1' for day in WEEKDAYS),
                    _date(row['start_date']),
                    _date(row['end_date']),
                )

        exceptions = {}
        if 'calendar_dates.txt' in names:
            for row in _rows(archive, 'calendar_dates.txt'):
                exceptions.setdefault(_date(row['date']), {})[row['service_id']] = row['exception_type'] == '1'

        return cls(service_hours, calendar, exceptions)

    def services_on(self, date):
        running = {
            service for service, (days, start, end) in self.calendar.items()
            if start <= date <= end and days[date.weekday()]
        }
        for service, added in self.exceptions.get(date, {}).items():
            if added:
                running.add(service)
            else:
                running.discard(service)
        return running

    def hours_on(self, date):
        """(first_s, last_s) after that day's midnight, or None if nothing runs."""
        spans = [self.service_hours[s] for s in self.services_on(date) if s in self.service_hours]
        if not spans:
            return None
        return min(start for start, _ in spans), max(end for _, end in spans)


def _date(text):
    return datetime.datetime.strptime(text.strip(), '%Y%m%d').date()


class ServiceClock:
    """Whether a feed should have buses on the road right now."""

    def __init__(self, config):
        self.offset_s = config.timezone_offset_s
        self.default = (config.service_hours.default_start, config.service_hours.default_end)
        self.margin_s = config.service_hours.margin_s
        self.timetables = {}

    def use(self, feed_id, timetable):
        self.timetables[feed_id] = timetable

    def _hours(self, feed_id, date):
        timetable = self.timetables.get(feed_id)
        hours = timetable.hours_on(date) if timetable else None
        return hours or self.default

    def in_service(self, feed_id, now):
        """
        From the first departure until the last arrival plus a margin. No margin
        before the first departure: until a bus is due, an empty feed is normal.
        """
        today = local_date(now, self.offset_s)
        t = seconds_into_day(now, self.offset_s)
        start, end = self._hours(feed_id, today)
        if start <= t <= end + self.margin_s:
            return True
        # Yesterday's last trips may run past midnight: GTFS writes them as 24:xx.
        _, late = self._hours(feed_id, today - datetime.timedelta(days=1))
        return t + DAY <= late + self.margin_s


class TimetableStore:
    """The last good archive of each feed, on disk."""

    def __init__(self, directory):
        self.directory = directory

    def path(self, feed_id):
        return os.path.join(self.directory, f'{feed_id}.zip')

    def fetched_at(self, feed_id):
        try:
            return os.path.getmtime(self.path(feed_id))
        except OSError:
            return None

    def load(self, feed_id):
        try:
            with open(self.path(feed_id), 'rb') as fh:
                return fh.read()
        except OSError:
            return None

    def save(self, feed_id, data, fetched_at=None):
        """
        Keep `data` only once it is known to be readable; returns its Timetable.

        `fetched_at` stamps the file with the worker's own clock, so its age is
        measured on the same clock that decides when to fetch again.
        """
        timetable = Timetable.read(data)
        os.makedirs(self.directory, exist_ok=True)
        temporary = self.path(feed_id) + '.tmp'
        with open(temporary, 'wb') as fh:
            fh.write(data)
        if fetched_at is not None:
            os.utime(temporary, (fetched_at, fetched_at))
        os.replace(temporary, self.path(feed_id))
        return timetable
