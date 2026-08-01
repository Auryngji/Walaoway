"""The shapes every source is turned into, so nothing past an adapter knows
which source a bus came from."""

from dataclasses import asdict, dataclass, field


@dataclass(frozen=True, slots=True)
class VehiclePosition:
    source: str
    feed_id: str
    vehicle_id: str
    lat: float
    lon: float
    position_timestamp: int  # when the bus says it was here, epoch seconds
    received_at: float       # when this worker heard it, epoch seconds
    trip_id: str | None = None
    route_id: str | None = None
    direction_id: int | None = None
    bearing: float | None = None
    speed_mps: float | None = None
    # The only id a rider can check against the bus in front of them.
    plate: str | None = None

    def record(self):
        """As a dict for the raw files, without the fields the feed left out."""
        return {key: value for key, value in asdict(self).items() if value is not None}


@dataclass(frozen=True, slots=True)
class FeedReading:
    """One response from one feed, parsed."""
    header_timestamp: int | None  # when the feed says it was built
    vehicles: list = field(default_factory=list)
