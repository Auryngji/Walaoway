"""One HTTP GET, with the facts the poll log wants about it.

urllib rather than a package: it follows data.gov.my's redirect to the S3
bucket that holds the timetables, and nothing else here needs more.
"""

import time
import urllib.error
import urllib.request
from dataclasses import dataclass


class FetchError(Exception):
    def __init__(self, message, status=None, latency_ms=None):
        super().__init__(message)
        self.status = status
        self.latency_ms = latency_ms


@dataclass
class Response:
    status: int
    body: bytes
    latency_ms: int


def get(url, timeout, user_agent):
    started = time.monotonic()
    elapsed = lambda: int((time.monotonic() - started) * 1000)
    request = urllib.request.Request(url, headers={'User-Agent': user_agent})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return Response(status=response.status, body=body, latency_ms=elapsed())
    except urllib.error.HTTPError as err:
        raise FetchError(f'HTTP {err.code}', status=err.code, latency_ms=elapsed()) from err
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        reason = getattr(err, 'reason', None) or err
        raise FetchError(f'{type(err).__name__}: {reason}', latency_ms=elapsed()) from err
