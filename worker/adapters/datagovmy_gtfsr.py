"""data.gov.my's GTFS-Realtime vehicle positions.

Field numbers from gtfs-realtime.proto, the same ones js/lib/gtfs-rt.js and the
old recorder read. Two things about this particular feed shape what comes out:

- Speed arrives in km/h, although the spec says metres per second: medians of
  18-30 and highs of 77 on 29 Sep 2026, which as m/s would be 280 km/h. The
  feed's config says which unit to expect, and this converts to m/s.
- No direction_id is sent, and the vehicle id and the plate are the same text.
"""

import math

from worker.model import FeedReading, VehiclePosition
from worker.protobuf import FIXED32, LENGTH, VARINT, as_float, as_text, fields

NAME = 'datagovmy_gtfsr'

# FeedMessage
HEADER = 1
ENTITY = 2

# FeedHeader
HEADER_TIMESTAMP = 3

# FeedEntity
ENTITY_ID = 1
VEHICLE = 4

# VehiclePosition
TRIP = 1
POSITION = 2
TIMESTAMP = 5
DESCRIPTOR = 8

# TripDescriptor
TRIP_ID = 1
ROUTE_ID = 5
DIRECTION_ID = 6

# Position
LATITUDE = 1
LONGITUDE = 2
BEARING = 3
SPEED = 5

# VehicleDescriptor
VEHICLE_ID = 1
VEHICLE_LABEL = 2
PLATE = 3

KMH_PER_MPS = 3.6


class Adapter:
    def __init__(self, feed):
        self.feed_id = feed.id
        self.speed_scale = 1 / KMH_PER_MPS if feed.speed_unit == 'kmh' else 1.0

    def parse(self, body, received_at):
        header_timestamp = None
        vehicles = []

        for number, wire, value in fields(body):
            if number == HEADER and wire == LENGTH:
                header_timestamp = _header_timestamp(value)
            elif number == ENTITY and wire == LENGTH:
                vehicle = self._entity(value, received_at)
                if vehicle:
                    vehicles.append(vehicle)

        return FeedReading(header_timestamp=header_timestamp, vehicles=vehicles)

    def _entity(self, body, received_at):
        entity_id = ''
        vehicle = None
        for number, wire, value in fields(body):
            if number == ENTITY_ID and wire == LENGTH:
                entity_id = as_text(value)
            elif number == VEHICLE and wire == LENGTH:
                vehicle = value
        if vehicle is None:
            return None

        trip, position, who, reported = {}, {}, {}, 0
        for number, wire, value in fields(vehicle):
            if number == TRIP and wire == LENGTH:
                trip = _trip(value)
            elif number == POSITION and wire == LENGTH:
                position = _position(value)
            elif number == DESCRIPTOR and wire == LENGTH:
                who = _descriptor(value)
            elif number == TIMESTAMP and wire == VARINT:
                reported = value

        lat, lon = position.get('lat'), position.get('lon')
        # A bus that did not say where it was has no honest place on a map.
        if lat is None or lon is None:
            return None

        speed = position.get('speed')
        bearing = position.get('bearing')
        route_id = trip.get('route_id') or None

        return VehiclePosition(
            source=NAME,
            feed_id=self.feed_id,
            # The feed's entity id is a row number that means nothing between
            # one poll and the next, so it is the last resort.
            vehicle_id=who.get('id') or who.get('plate') or who.get('label') or f'{route_id or ""}#{entity_id}',
            lat=lat,
            lon=lon,
            position_timestamp=reported,
            received_at=received_at,
            trip_id=trip.get('trip_id') or None,
            route_id=route_id,
            direction_id=trip.get('direction_id'),
            bearing=bearing if bearing is not None and math.isfinite(bearing) else None,
            speed_mps=speed * self.speed_scale if speed is not None and math.isfinite(speed) else None,
            plate=who.get('plate') or who.get('label') or who.get('id') or None,
        )


def _header_timestamp(body):
    for number, wire, value in fields(body):
        if number == HEADER_TIMESTAMP and wire == VARINT:
            return value or None
    return None


def _trip(body):
    trip = {}
    for number, wire, value in fields(body):
        if number == TRIP_ID and wire == LENGTH:
            trip['trip_id'] = as_text(value)
        elif number == ROUTE_ID and wire == LENGTH:
            trip['route_id'] = as_text(value)
        elif number == DIRECTION_ID and wire == VARINT:
            trip['direction_id'] = value
    return trip


def _position(body):
    at = {}
    for number, wire, value in fields(body):
        if wire != FIXED32:
            continue
        if number == LATITUDE:
            at['lat'] = as_float(value)
        elif number == LONGITUDE:
            at['lon'] = as_float(value)
        elif number == BEARING:
            at['bearing'] = as_float(value)
        elif number == SPEED:
            at['speed'] = as_float(value)
    return at


def _descriptor(body):
    who = {}
    for number, wire, value in fields(body):
        if wire != LENGTH:
            continue
        if number == VEHICLE_ID:
            who['id'] = as_text(value)
        elif number == VEHICLE_LABEL:
            who['label'] = as_text(value)
        elif number == PLATE:
            who['plate'] = as_text(value)
    return who
