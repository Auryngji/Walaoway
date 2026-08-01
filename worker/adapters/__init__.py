"""Sources of bus positions, each turned into VehiclePosition records.

An adapter is anything with

    parse(body: bytes, received_at: float) -> FeedReading

built from one feed's config. It only parses: fetching, rate limiting and
deciding when to ask are the scheduler's, so a new source is one module here
and one entry in ADAPTERS, and nothing else changes. A source that pushes
rather than being polled (riders' phones, say) would need a way in beside the
scheduler, but still hands over the same records.
"""

from worker.adapters import datagovmy_gtfsr

ADAPTERS = {
    datagovmy_gtfsr.NAME: datagovmy_gtfsr.Adapter,
}


def build(feed):
    """The adapter a feed's config names."""
    try:
        return ADAPTERS[feed.adapter](feed)
    except KeyError:
        raise ValueError(f'feeds.{feed.id}: no adapter called "{feed.adapter}"') from None
