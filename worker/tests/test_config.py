import copy
import json
import os
import unittest

from worker import config

REPO_CONFIG = os.path.join(os.path.dirname(__file__), '..', '..', 'config', 'walaoway.json')


def repo_raw():
    with open(REPO_CONFIG, encoding='utf-8') as fh:
        return json.load(fh)


class RepoConfigTest(unittest.TestCase):
    def test_the_shipped_config_loads(self):
        cfg = config.load(REPO_CONFIG)
        self.assertEqual([f.id for f in cfg.enabled_feeds],
                         ['rapid-bus-kl', 'rapid-bus-mrtfeeder', 'rapid-bus-penang'])
        self.assertEqual(cfg.timezone_offset_s, 8 * 3600)
        self.assertEqual(cfg.polling.static_refresh_at, 4 * 3600)
        self.assertEqual(cfg.polling.interval_s, 60)
        self.assertEqual(cfg.polling.down_interval_s, 180)
        self.assertEqual(cfg.attribution, 'Data: Prasarana via data.gov.my (CC BY 4.0)')

    def test_every_realtime_url_keeps_its_trailing_slash(self):
        # Without it the API answers 301 and every poll pays two round trips.
        for feed in config.load(REPO_CONFIG).feeds.values():
            self.assertIn('/?category=', feed.realtime_url)
            self.assertIn('/?category=', feed.static_url)

    def test_bounds_of_a_feed_come_from_its_region(self):
        cfg = config.load(REPO_CONFIG)
        self.assertEqual(cfg.bounds_of('rapid-bus-penang'), [(100.14, 5.07, 100.60, 5.69)])


class RejectsTest(unittest.TestCase):
    def assertRejected(self, raw, fragment):
        with self.assertRaises(config.ConfigError) as caught:
            config.parse(raw)
        self.assertIn(fragment, str(caught.exception))

    def test_a_region_naming_an_unknown_feed(self):
        raw = repo_raw()
        raw['regions'][0]['feeds'].append('rapid-bus-nowhere')
        self.assertRejected(raw, 'rapid-bus-nowhere')

    def test_polling_over_the_upstream_budget(self):
        raw = repo_raw()
        raw['polling']['interval_s'] = 30  # 3 feeds x 2 a minute = 6 > 4
        self.assertRejected(raw, 'over the limit')

    def test_a_disabled_feed_does_not_count_against_the_budget(self):
        raw = repo_raw()
        raw['polling']['interval_s'] = 30
        raw['feeds']['rapid-bus-kl']['enabled'] = False
        raw['feeds']['rapid-bus-penang']['enabled'] = False
        self.assertEqual(len(config.parse(raw).enabled_feeds), 1)

    def test_bounds_the_wrong_way_round(self):
        raw = repo_raw()
        raw['regions'][1]['bounds'] = [100.60, 5.07, 100.14, 5.69]
        self.assertRejected(raw, 'west < east')

    def test_an_unknown_speed_unit(self):
        raw = repo_raw()
        raw['feeds']['rapid-bus-kl']['speed_unit'] = 'mph'
        self.assertRejected(raw, 'speed_unit')

    def test_a_missing_key_is_named(self):
        raw = repo_raw()
        del raw['polling']['stale_after_s']
        self.assertRejected(raw, 'polling.stale_after_s: missing')

    def test_true_where_a_number_was_meant(self):
        raw = repo_raw()
        raw['polling']['interval_s'] = True
        self.assertRejected(raw, 'polling.interval_s')

    def test_a_bad_time_of_day(self):
        raw = repo_raw()
        raw['polling']['static_refresh_at'] = '25:00'
        self.assertRejected(raw, 'static_refresh_at')

    def test_an_enabled_feed_in_no_region(self):
        raw = repo_raw()
        raw['feeds']['rapid-bus-kuantan'] = copy.deepcopy(raw['feeds']['rapid-bus-kl'])
        raw['polling']['interval_s'] = 60
        raw['polling']['rate_limit_per_minute'] = 4
        self.assertRejected(raw, 'in no region')


if __name__ == '__main__':
    unittest.main()
