import datetime
import io
import os
import tempfile
import unittest
import zipfile

from worker import timetable
from worker.timetable import ServiceClock, Timetable, TimetableError, TimetableStore
from worker.tests.support import NOON_MYT, repo_config

MYT = 8 * 3600


def gtfs(**files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        for name, text in files.items():
            archive.writestr(name.replace('_txt', '.txt'), text.strip() + '\n')
    return buf.getvalue()


EXACT = gtfs(
    trips_txt="""
route_id,service_id,trip_id
101,weekday,early
101,weekday,late
101,weekend,sat
""",
    stop_times_txt="""
trip_id,arrival_time,departure_time,stop_id,stop_sequence
early,05:30:00,05:30:00,A,1
early,06:10:00,06:10:00,B,2
late,23:50:00,23:50:00,A,1
late,24:40:00,24:40:00,B,2
sat,07:00:00,07:00:00,A,1
sat,07:45:00,07:45:00,B,2
""",
    calendar_txt="""
service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
weekday,1,1,1,1,1,0,0,20260901,20261031
weekend,0,0,0,0,0,1,1,20260901,20261031
""",
    calendar_dates_txt="""
service_id,date,exception_type
weekday,20260930,2
weekend,20260930,1
""",
)

FREQUENT = gtfs(
    trips_txt="""
route_id,service_id,trip_id
B100,weekday,template
""",
    stop_times_txt="""
trip_id,arrival_time,departure_time,stop_id,stop_sequence
template,06:15:00,06:15:00,A,1
template,07:00:00,07:00:00,B,2
""",
    frequencies_txt="""
trip_id,start_time,end_time,headway_secs,exact_times
template,06:00:00,12:00:00,1800,0
template,12:00:00,22:30:00,900,0
""",
    calendar_txt="""
service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date
weekday,1,1,1,1,1,0,0,20200401,20270331
""",
)

TUESDAY = datetime.date(2026, 9, 29)


class HoursTest(unittest.TestCase):
    def test_exact_times_run_from_the_first_departure_to_the_last_arrival(self):
        self.assertEqual(Timetable.read(EXACT).hours_on(TUESDAY), (5 * 3600 + 1800, 24 * 3600 + 2400))

    def test_the_weekend_runs_its_own_service(self):
        saturday = datetime.date(2026, 10, 3)
        self.assertEqual(Timetable.read(EXACT).hours_on(saturday), (7 * 3600, 7 * 3600 + 2700))

    def test_calendar_dates_add_and_remove_services(self):
        # 30 Sep: weekday service removed, weekend service added.
        wednesday = datetime.date(2026, 9, 30)
        self.assertEqual(Timetable.read(EXACT).hours_on(wednesday), (7 * 3600, 7 * 3600 + 2700))

    def test_a_frequency_timetable_runs_to_the_last_start_plus_one_trip(self):
        # 06:00 to 22:30, and the last departure takes 45 minutes.
        self.assertEqual(Timetable.read(FREQUENT).hours_on(TUESDAY), (6 * 3600, 23 * 3600 + 900))

    def test_outside_the_calendar_nothing_runs(self):
        self.assertIsNone(Timetable.read(EXACT).hours_on(datetime.date(2026, 11, 5)))

    def test_an_archive_without_trips_is_refused(self):
        with self.assertRaises(TimetableError):
            Timetable.read(gtfs(calendar_txt='service_id\nx'))
        with self.assertRaises(TimetableError):
            Timetable.read(b'<html>Service Unavailable</html>')


class ServiceClockTest(unittest.TestCase):
    def clock(self, archive=EXACT):
        clock = ServiceClock(repo_config())
        clock.use('feed', Timetable.read(archive))
        return clock

    def at(self, date, hh, mm):
        midnight_utc = datetime.datetime(date.year, date.month, date.day, tzinfo=datetime.timezone.utc).timestamp()
        return midnight_utc - MYT + hh * 3600 + mm * 60

    def test_the_day_starts_at_the_first_departure_and_ends_with_a_margin(self):
        clock = self.clock()
        self.assertTrue(clock.in_service('feed', self.at(TUESDAY, 12, 0)))
        self.assertFalse(clock.in_service('feed', self.at(TUESDAY, 5, 16)))  # the 05:30 is not due yet
        self.assertTrue(clock.in_service('feed', self.at(TUESDAY, 5, 30)))

    def test_the_last_trip_past_midnight_belongs_to_the_day_before(self):
        clock = self.clock()
        wednesday = datetime.date(2026, 9, 30)  # its own service starts at 07:00
        self.assertTrue(clock.in_service('feed', self.at(wednesday, 0, 50)))  # yesterday's 24:40 + margin
        self.assertFalse(clock.in_service('feed', self.at(wednesday, 1, 30)))

    def test_no_timetable_falls_back_to_the_default_hours(self):
        clock = ServiceClock(repo_config())
        self.assertTrue(clock.in_service('feed', NOON_MYT))
        self.assertFalse(clock.in_service('feed', NOON_MYT - 9 * 3600))  # 03:00

    def test_an_expired_calendar_falls_back_to_the_default_hours(self):
        clock = self.clock()
        self.assertTrue(clock.in_service('feed', self.at(datetime.date(2026, 11, 5), 12, 0)))


class LocalTimeTest(unittest.TestCase):
    def test_the_next_4am_is_today_before_it_and_tomorrow_after(self):
        noon = NOON_MYT
        four_tomorrow = noon + 16 * 3600
        self.assertEqual(timetable.next_local_time(noon, 4 * 3600, MYT), four_tomorrow)
        self.assertEqual(timetable.next_local_time(noon - 9 * 3600, 4 * 3600, MYT), noon - 8 * 3600)


class StoreTest(unittest.TestCase):
    def test_only_a_readable_archive_replaces_the_last_one(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TimetableStore(directory)
            self.assertIsNone(store.load('feed'))
            store.save('feed', EXACT)
            with self.assertRaises(TimetableError):
                store.save('feed', b'not a zip')
            self.assertEqual(store.load('feed'), EXACT)
            self.assertIsNotNone(store.fetched_at('feed'))
            self.assertEqual(os.listdir(directory), ['feed.zip'])


if __name__ == '__main__':
    unittest.main()
