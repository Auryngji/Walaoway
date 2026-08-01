"""The one budget every request to data.gov.my is paid from.

data.gov.my allows four requests a minute across GTFS Static and Realtime, and
does not say whether that is per address or per endpoint. The safe reading is
one budget for everything this server sends, so there is exactly one bucket.

With a capacity of 1 the bucket is also a minimum gap: at four a minute no two
requests are closer than 15 seconds, which keeps every 60-second window at
four or fewer however the API happens to count them. A bigger capacity allows
bursts, and a burst can put eight requests in one window.
"""

EPSILON = 1e-9


class TokenBucket:
    def __init__(self, per_minute, capacity, now, last_request_at=None):
        """
        `last_request_at` is when this server last asked, if known — so a worker
        that restarts in a loop does not get a fresh token every time it starts.
        """
        self.rate = per_minute / 60.0
        self.capacity = float(capacity)
        self.updated = now
        if last_request_at is None:
            self.tokens = self.capacity
        else:
            self.tokens = min(self.capacity, max(0.0, (now - last_request_at) * self.rate))
        self.held_until = 0.0

    def _refill(self, now):
        if now > self.updated:
            self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
            self.updated = now

    def available_at(self, now):
        """The earliest moment a request may go out."""
        self._refill(now)
        ready = now if self.tokens >= 1 - EPSILON else now + (1 - self.tokens) / self.rate
        return max(ready, self.held_until)

    def take(self, now):
        """Spend one token. False, and nothing spent, if there is none yet."""
        if self.available_at(now) > now + EPSILON:
            return False
        self.tokens -= 1
        return True

    def hold(self, until):
        """Send nothing before `until`. What a 429 asks for."""
        self.held_until = max(self.held_until, until)
