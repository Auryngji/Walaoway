"""How each feed is doing, in four words a banner can be written from.

live       fresh data with buses in it
degraded   something is off but there is still something to show: retrying
           after a failure, a first empty answer, a feed that stopped refreshing
down       during service hours, empty for several polls in a row or failing
           for minutes: nothing live to show
off_hours  outside the timetable's hours, where an empty feed is normal

The state is worked out from counters when asked, not stored, so it can never
disagree with what the polls actually said.
"""

from worker import outcome

LIVE = 'live'
DEGRADED = 'degraded'
DOWN = 'down'
OFF_HOURS = 'off_hours'


class FeedHealth:
    def __init__(self, polling, hide_after_s):
        self.polling = polling
        self.hide_after_s = hide_after_s

        self.polled = False
        self.last_outcome = None
        self.last_error = None
        self.empty = False             # the newest build held no buses
        self.consecutive_empties = 0   # empty builds in a row, during service hours
        self.failing_since = None

        # The newest build of the feed seen, whatever it held.
        self.header_timestamp = None
        # The last time a response came back readable.
        self.last_success_at = None
        # Facts about the last data worth showing.
        self.last_data_timestamp = None
        self.vehicle_count = 0

    def record(self, result, now, header_timestamp=None, vehicle_count=0,
               newest_position=None, error=None, in_service=True):
        self.polled = True
        self.last_outcome = result

        if result in (outcome.FAILED, outcome.THROTTLED):
            self.last_error = error or result
            if self.failing_since is None:
                self.failing_since = now
            return

        # Anything else is a response that came back and parsed.
        self.failing_since = None
        self.last_error = None
        self.last_success_at = now
        if header_timestamp:
            self.header_timestamp = header_timestamp

        if result == outcome.EMPTY:
            self.empty = True
            # Only empties in service hours count towards down. A night of them
            # is a night; counted, it greeted the morning as an outage before
            # the first bus was due (Penang, 05:15 on 30 Sep 2026).
            self.consecutive_empties = self.consecutive_empties + 1 if in_service else 0
        elif result == outcome.OK:
            self.empty = False
            self.consecutive_empties = 0
            self.vehicle_count = vehicle_count
            self.last_data_timestamp = newest_position

    def state(self, now, in_service):
        """(state, reason). The reason is for logs and status files, not riders."""
        quiet = OFF_HOURS if not in_service else None

        if not self.polled:
            return quiet or DEGRADED, 'starting'

        if self.failing_since is not None:
            if quiet:
                return quiet, f'failing outside service hours: {self.last_error}'
            if now - self.failing_since >= self.polling.failing_down_after_s:
                return DOWN, f'failing since {int(now - self.failing_since)}s: {self.last_error}'
            return DEGRADED, f'retrying: {self.last_error}'

        if self.empty:
            if quiet:
                return quiet, 'empty outside service hours'
            if self.consecutive_empties >= self.polling.empty_polls_before_down:
                return DOWN, f'empty for {self.consecutive_empties} polls'
            return DEGRADED, f'empty for {self.consecutive_empties} polls in service hours'

        age = now - self.header_timestamp if self.header_timestamp else None
        if age is not None and age > self.polling.stale_after_s:
            if quiet:
                return quiet, 'not refreshing outside service hours'
            # Past the point where every bus in it would be hidden anyway.
            if age > self.hide_after_s:
                return DOWN, f'not refreshed for {int(age)}s'
            return DEGRADED, f'not refreshed for {int(age)}s'

        return LIVE, ''
