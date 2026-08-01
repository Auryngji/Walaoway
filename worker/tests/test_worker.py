import dataclasses
import json
import math
import os
import tempfile
import unittest

from worker import health, rawstore
from worker.fetch import FetchError, Response
from worker.run import Worker
from worker.tests import feeds
from worker.tests.support import NOON_MYT, repo_config
from worker.tests.test_ratelimit import most_in_any_minute
from worker.tests.test_timetable import EXACT, gtfs


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Upstream:
    """data.gov.my as a script: each URL answers its list in turn, then repeats the last."""

    def __init__(self, clock):
        self.clock = clock
        self.answers = {}
        self.calls = []

    def answer(self, url, *replies):
        self.answers[url] = list(replies)

    def get(self, url, timeout, user_agent):
        self.calls.append((self.clock(), url))
        replies = self.answers.get(url) or [FetchError('HTTP 404', status=404)]
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if callable(reply):
            reply = reply()
        if isinstance(reply, Exception):
            raise reply
        return Response(status=200, body=reply, latency_ms=120)


def penang_buses(now, count=2):
    return feeds.feed(int(now) - 15, *[
        feeds.vehicle(5.40 + i / 100, 100.33, int(now) - 40, plate=f'PLV{i}', route_id='101', speed=36.0)
        for i in range(count)
    ])


class WorkerTest(unittest.TestCase):
    def setUp(self):
        # A cleanup, not tearDown: cleanups run last-in first-out, so every
        # worker's database is closed before Windows is asked to delete it.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = Clock(NOON_MYT)
        self.upstream = Upstream(self.clock)
        self.config = repo_config()
        self.urls = {feed.id: feed for feed in self.config.enabled_feeds}
        for feed in self.config.enabled_feeds:
            self.upstream.answer(feed.static_url, EXACT)
            self.upstream.answer(feed.realtime_url, lambda: penang_buses(self.clock()))

    def worker(self, config=None):
        worker = Worker(config or self.config, self.tmp.name, get=self.upstream.get, clock=self.clock)
        self.addCleanup(worker.db.close)
        return worker

    def run_until(self, worker, end):
        while self.clock.t < end:
            wait = worker.tick()
            self.clock.t += wait if wait else 0.001

    def only_penang(self):
        feeds_ = {k: dataclasses.replace(v, enabled=(k == 'rapid-bus-penang'))
                  for k, v in self.config.feeds.items()}
        return dataclasses.replace(self.config, feeds=feeds_)

    def rows(self, worker, sql):
        return worker.db.connection.execute(sql).fetchall()

    def test_a_healthy_feed_is_kept_logged_and_written(self):
        penang = self.urls['rapid-bus-penang'].realtime_url
        self.upstream.answer(penang, lambda: penang_buses(self.clock()))
        worker = self.worker(self.only_penang())

        self.run_until(worker, NOON_MYT + 1)

        held = worker.last_good['rapid-bus-penang']
        self.assertEqual([bus.plate for bus in held.vehicles], ['PLV0', 'PLV1'])
        self.assertAlmostEqual(held.vehicles[0].speed_mps, 10.0, places=4)
        self.assertEqual(worker.status()['rapid-bus-penang']['state'], health.LIVE)
        self.assertEqual(self.rows(worker, "SELECT outcome, vehicle_count, http_status FROM feed_polls WHERE kind='realtime'"),
                         [('ok', 2, 200)])
        day = os.path.join(self.tmp.name, 'raw', 'rapid-bus-penang', '2026-09-29.ndjson.gz')
        self.assertEqual(len(rawstore.read(day)), 2)

        # And the phones' files. This timetable has no route 101, so the two
        # buses are listed under the code they report, where they are.
        public = os.path.join(self.tmp.name, 'public', 'v1')
        with open(os.path.join(public, 'status.json')) as fh:
            self.assertEqual(json.load(fh)['feeds']['rapid-bus-penang']['state'], health.LIVE)
        with open(os.path.join(public, 'penang', 'summary.json')) as fh:
            self.assertEqual([(r['code'], r['vehicles'], r['unlisted']) for r in json.load(fh)['routes']],
                             [('101', 2, True)])

    def test_the_timetable_is_fetched_at_start_and_then_at_4am(self):
        worker = self.worker(self.only_penang())
        self.run_until(worker, NOON_MYT + 20)
        self.assertEqual(self.rows(worker, "SELECT outcome FROM feed_polls WHERE kind='static'"), [('ok',)])
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, 'static', 'rapid-bus-penang.zip')))
        self.assertEqual(worker.scheduler.timing['rapid-bus-penang'].static_due, NOON_MYT + 16 * 3600)

    def test_a_fresh_timetable_on_disk_is_not_fetched_again(self):
        self.run_until(self.worker(self.only_penang()), NOON_MYT + 20)
        self.clock.t = NOON_MYT + 3600
        again = self.worker(self.only_penang())
        self.assertEqual(again.scheduler.timing['rapid-bus-penang'].static_due, NOON_MYT + 16 * 3600)

    def test_a_stale_timetable_on_disk_is_fetched_at_start(self):
        self.run_until(self.worker(self.only_penang()), NOON_MYT + 20)
        self.clock.t = NOON_MYT + 21 * 3600
        again = self.worker(self.only_penang())
        self.assertEqual(again.scheduler.timing['rapid-bus-penang'].static_due, self.clock.t)

    def test_rapid_kl_empty_all_day_goes_down_and_slows_to_every_three_minutes(self):
        kl = self.urls['rapid-bus-kl'].realtime_url
        self.upstream.answer(kl, lambda: feeds.feed(int(self.clock()) - 45))
        cfg = dataclasses.replace(self.config, feeds={
            k: dataclasses.replace(v, enabled=(k == 'rapid-bus-kl')) for k, v in self.config.feeds.items()})
        worker = self.worker(cfg)

        self.run_until(worker, NOON_MYT + 20 * 60)

        status = worker.status()['rapid-bus-kl']
        self.assertEqual(status['state'], health.DOWN)
        self.assertIn('empty', status['reason'])
        polls = [t for t, url in self.upstream.calls if url == kl]
        gaps = [b - a for a, b in zip(polls, polls[1:])]
        self.assertEqual(gaps[:3], [60.0, 60.0, 60.0])
        self.assertTrue(all(abs(g - 180) < 1 for g in gaps[3:]), gaps)

    def test_a_429_is_logged_and_holds_everything(self):
        penang = self.urls['rapid-bus-penang'].realtime_url
        self.upstream.answer(penang, FetchError('HTTP 429', status=429, latency_ms=80),
                             lambda: penang_buses(self.clock()))
        worker = self.worker(self.only_penang())
        self.run_until(worker, NOON_MYT + 1)
        self.assertEqual(self.rows(worker, "SELECT outcome, http_status FROM feed_polls WHERE kind='realtime'"),
                         [('throttled', 429)])
        self.assertEqual(worker.scheduler.next_job(self.clock()).start, NOON_MYT + 60)

    def test_unreadable_bytes_are_a_failure_not_an_empty_feed(self):
        penang = self.urls['rapid-bus-penang'].realtime_url
        self.upstream.answer(penang, b'\xff\xff\xff')
        worker = self.worker(self.only_penang())
        self.run_until(worker, NOON_MYT + 1)
        [(result, error)] = self.rows(worker, "SELECT outcome, error FROM feed_polls WHERE kind='realtime'")
        self.assertEqual(result, 'failed')
        self.assertIn('unreadable', error)
        self.assertEqual(worker.health['rapid-bus-penang'].consecutive_empties, 0)

    def test_the_last_good_answer_survives_a_bad_one(self):
        penang = self.urls['rapid-bus-penang'].realtime_url
        self.upstream.answer(penang, lambda: penang_buses(self.clock()), FetchError('timed out'))
        worker = self.worker(self.only_penang())
        self.run_until(worker, NOON_MYT + 120)
        self.assertEqual(len(worker.last_good['rapid-bus-penang'].vehicles), 2)
        self.assertEqual(worker.status()['rapid-bus-penang']['state'], health.DEGRADED)

    def test_a_restart_keeps_to_the_budget(self):
        penang = self.urls['rapid-bus-penang'].realtime_url
        self.upstream.answer(penang, lambda: penang_buses(self.clock()))
        self.run_until(self.worker(self.only_penang()), NOON_MYT + 1)
        self.clock.t = NOON_MYT + 5
        restarted = self.worker(self.only_penang())
        self.assertGreaterEqual(restarted.scheduler.next_job(self.clock()).start, NOON_MYT + 15)

    def test_a_bus_teaches_travel_times_and_the_books_are_kept(self):
        # A 4 km road east through George Town, stops every kilometre, and one
        # bus on it at 500 m a minute.
        base_lon, lat = 100.30, 5.40
        per_m = 1 / (111_320 * math.cos(math.radians(lat)))
        road = gtfs(
            shapes_txt='shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n'
                       f'S1,{lat},{base_lon},1\nS1,{lat},{base_lon + 4000 * per_m},2',
            trips_txt='trip_id,route_id,direction_id,shape_id,service_id\nT1,101,0,S1,wd',
            stops_txt='stop_id,stop_lat,stop_lon\n' + ''.join(
                f'{s},{lat},{base_lon + m * per_m}\n' for s, m in zip('ABCD', (0, 1000, 2000, 3000))),
            stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n' + ''.join(
                f'T1,{s},{i},06:00:00,06:00:00\n' for i, s in enumerate('ABCD', 1)),
            calendar_txt='service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,'
                         'start_date,end_date\nwd,1,1,1,1,1,1,1,20260101,20261231',
        )
        penang = self.urls['rapid-bus-penang']
        self.upstream.answer(penang.static_url, road)
        start = self.clock()

        def moving_bus():
            reported = int(self.clock()) - 10
            metres = min(100 + (reported - start) * 500 / 60, 3900)
            return feeds.feed(reported, feeds.vehicle(lat, base_lon + metres * per_m, reported,
                                                       plate='PLV7', route_id='101', trip_id='T1'))
        self.upstream.answer(penang.realtime_url, moving_bus)
        worker = self.worker(self.only_penang())

        self.run_until(worker, NOON_MYT + 3600 + 5)  # past the top of the hour

        learned = self.rows(worker, 'SELECT s.from_stop, s.to_stop, round(t.median_s)'
                                    ' FROM segment_stats t JOIN segments s ON s.id = t.segment_id ORDER BY 1')
        self.assertEqual(learned, [('B', 'C', 120.0), ('C', 'D', 120.0)])
        self.assertEqual(self.rows(worker, 'SELECT COUNT(*) FROM feed_uptime_hourly'), [(1,)])

        self.run_until(worker, NOON_MYT + 15.5 * 3600 + 5)  # 03:30 the next morning
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, 'backups')), ['walaoway-2026-09-30.sqlite3'])

    def test_the_heartbeat_is_called_every_five_minutes_and_its_failures_are_harmless(self):
        beat = 'https://monitor.example/ping/abc'
        self.upstream.answer(beat, b'ok', FetchError('HTTP 503', status=503), b'ok')
        worker = Worker(self.only_penang(), self.tmp.name, get=self.upstream.get, clock=self.clock,
                        heartbeat_url=beat)
        self.addCleanup(worker.db.close)
        self.run_until(worker, NOON_MYT + 16 * 60)
        beats = [t - NOON_MYT for t, url in self.upstream.calls if url == beat]
        self.assertEqual([round(b) for b in beats], [0, 300, 600, 900])

    def test_feeds_are_named_for_the_banner(self):
        worker = self.worker(self.only_penang())
        self.run_until(worker, NOON_MYT + 1)
        public = os.path.join(self.tmp.name, 'public', 'v1')
        with open(os.path.join(public, 'status.json')) as fh:
            self.assertEqual(json.load(fh)['feeds']['rapid-bus-penang']['name'], 'Rapid Penang')
        with open(os.path.join(public, 'regions.json')) as fh:
            penang = [r for r in json.load(fh)['regions'] if r['id'] == 'penang'][0]
        self.assertEqual(penang['feeds'], [{'id': 'rapid-bus-penang', 'name': 'Rapid Penang'}])

    def test_an_hour_of_all_three_feeds_stays_inside_four_a_minute(self):
        for feed in self.config.enabled_feeds:
            self.upstream.answer(feed.realtime_url, lambda: penang_buses(self.clock(), count=0))
        self.upstream.answer(self.urls['rapid-bus-penang'].realtime_url, lambda: penang_buses(self.clock()))
        worker = self.worker()
        self.run_until(worker, NOON_MYT + 3600)
        self.assertLessEqual(most_in_any_minute([t for t, _ in self.upstream.calls]), 4)
        self.assertEqual(worker.status()['rapid-bus-penang']['state'], health.LIVE)


if __name__ == '__main__':
    unittest.main()
