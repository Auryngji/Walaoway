import datetime
import unittest

from worker.schedule import Schedule
from worker.timetable import Timetable
from worker.tests.test_timetable import gtfs

MYT = 8 * 3600


def at(date, hh, mm):
    midnight = datetime.datetime(date.year, date.month, date.day, tzinfo=datetime.timezone.utc).timestamp()
    return midnight - MYT + hh * 3600 + mm * 60


TUESDAY = datetime.date(2026, 9, 29)
CALENDAR = ('service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n'
            'wd,1,1,1,1,1,0,0,20260101,20261231\nwe,0,0,0,0,0,1,1,20260101,20261231')

EXACT = gtfs(
    trips_txt='trip_id,route_id,direction_id,service_id\nt1,101,0,wd\nt2,101,0,wd\nt3,101,0,we\n'
              't4,101,1,wd\nlate,101,0,wd\nghost,101,0,wd',
    stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n'
                   't1,A,1,07:00:00,07:00:00\nt1,B,2,07:10:00,07:10:00\n'
                   't2,A,1,07:30:00,07:30:00\nt2,B,2,07:40:00,07:40:00\n'
                   't3,A,1,07:15:00,07:15:00\nt4,A,1,07:05:00,07:05:00\n'
                   'late,A,1,24:20:00,24:20:00',
    calendar_txt=CALENDAR,
)

FREQUENT = gtfs(
    trips_txt='trip_id,route_id,direction_id,service_id\ntemplate,B100,0,wd',
    stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n'
                   'template,A,1,06:15:00,06:15:00\ntemplate,B,2,06:45:00,06:45:00',
    frequencies_txt='trip_id,start_time,end_time,headway_secs,exact_times\n'
                    'template,06:00:00,09:00:00,900,0\ntemplate,09:00:00,22:00:00,1800,0',
    calendar_txt=CALENDAR,
)


def schedule(data):
    return Schedule.read(data, Timetable.read(data), MYT)


class ExactTest(unittest.TestCase):
    def test_the_next_departures_from_a_stop(self):
        found = schedule(EXACT).next_arrivals('101', '0', 'A', at(TUESDAY, 6, 50))
        self.assertEqual(found, [at(TUESDAY, 7, 0), at(TUESDAY, 7, 30)])

    def test_only_the_services_running_that_day(self):
        saturday = datetime.date(2026, 10, 3)
        self.assertEqual(schedule(EXACT).next_arrivals('101', '0', 'A', at(saturday, 6, 0)), [at(saturday, 7, 15)])

    def test_directions_are_kept_apart(self):
        self.assertEqual(schedule(EXACT).next_arrivals('101', '1', 'A', at(TUESDAY, 6, 0)), [at(TUESDAY, 7, 5)])

    def test_a_trip_after_midnight_belongs_to_the_day_before(self):
        wednesday = datetime.date(2026, 9, 30)
        self.assertEqual(schedule(EXACT).next_arrivals('101', '0', 'A', at(wednesday, 0, 5), count=1),
                         [at(wednesday, 0, 20)])

    def test_a_limit_on_how_far_ahead(self):
        self.assertEqual(schedule(EXACT).next_arrivals('101', '0', 'A', at(TUESDAY, 6, 0), within_s=1800), [])

    def test_a_trip_without_stop_times_and_an_unknown_stop_give_nothing(self):
        self.assertEqual(schedule(EXACT).next_arrivals('101', '0', 'Z', at(TUESDAY, 6, 0)), [])

    def test_exact_timetables_have_no_headway(self):
        self.assertIsNone(schedule(EXACT).headway('101', '0', at(TUESDAY, 7, 0)))


class FrequencyTest(unittest.TestCase):
    def test_the_headway_of_the_window_now(self):
        s = schedule(FREQUENT)
        self.assertEqual(s.headway('B100', '0', at(TUESDAY, 7, 0)), 900)
        self.assertEqual(s.headway('B100', '0', at(TUESDAY, 12, 0)), 1800)
        self.assertIsNone(s.headway('B100', '0', at(TUESDAY, 23, 0)))
        self.assertIsNone(s.headway('B100', '0', at(datetime.date(2026, 10, 3), 12, 0)))  # Saturday

    def test_template_times_are_not_promised_as_departures(self):
        self.assertEqual(schedule(FREQUENT).next_arrivals('B100', '0', 'A', at(TUESDAY, 6, 0)), [])


if __name__ == '__main__':
    unittest.main()
