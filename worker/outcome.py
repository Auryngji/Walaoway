"""What one poll of a live feed came back as.

Each is handled differently, because each means something different about the
feed: a refused request is worth retrying, an empty answer is not, and an
unchanged answer only means we asked a little early.
"""

OK = 'ok'                # new data with buses in it
EMPTY = 'empty'          # new data, no buses
UNCHANGED = 'unchanged'  # the same build of the feed as last time
FAILED = 'failed'        # timeout, server error, unreadable bytes
THROTTLED = 'throttled'  # 429: the upstream says slow down


def classify(header_timestamp, previous_header_timestamp, vehicle_count):
    """
    The outcome of a request that succeeded.

    Unchanged comes first: an identical build says nothing new, whether or not
    it has buses in it, and must not count as another empty poll. A feed with
    no header timestamp cannot be unchanged, only judged by what it holds.
    """
    if header_timestamp and header_timestamp == previous_header_timestamp:
        return UNCHANGED
    if vehicle_count == 0:
        return EMPTY
    return OK
