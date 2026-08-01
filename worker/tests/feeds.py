"""Build GTFS-Realtime bytes for tests, so a test says what the feed held."""

import struct


def _varint(n):
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _key(number, wire):
    return _varint(number << 3 | wire)


def _int(number, value):
    return _key(number, 0) + _varint(value)


def _bytes(number, value):
    if isinstance(value, str):
        value = value.encode('utf-8')
    return _key(number, 2) + _varint(len(value)) + value


def _float(number, value):
    return _key(number, 5) + struct.pack('<f', value)


def vehicle(lat, lon, reported, plate='WXY1234', route_id=None, trip_id=None,
            speed=None, bearing=None, entity_id='0', direction_id=None):
    trip = b''
    if trip_id is not None:
        trip += _bytes(1, trip_id)
    if route_id is not None:
        trip += _bytes(5, route_id)
    if direction_id is not None:
        trip += _int(6, direction_id)

    position = _float(1, lat) + _float(2, lon)
    if bearing is not None:
        position += _float(3, bearing)
    if speed is not None:
        position += _float(5, speed)

    body = b''
    if trip:
        body += _bytes(1, trip)
    body += _bytes(2, position)
    if reported:
        body += _int(5, reported)
    if plate is not None:
        body += _bytes(8, _bytes(1, plate) + _bytes(3, plate))

    return _bytes(1, entity_id) + _bytes(4, body)


def feed(header_timestamp, *vehicles):
    header = _bytes(1, '2.0')
    if header_timestamp:
        header += _int(3, header_timestamp)
    return _bytes(1, header) + b''.join(_bytes(2, v) for v in vehicles)


def entity_without_position(plate='NOFIX1'):
    body = _bytes(8, _bytes(1, plate))
    return _bytes(1, '9') + _bytes(4, body)
