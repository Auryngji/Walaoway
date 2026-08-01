"""Protocol Buffers wire format, the part a GTFS-Realtime feed needs.

Hand-written rather than generated, as js/lib/protobuf.js is: the feed uses
five field types and a few dozen field numbers, and a generated module would
mean a package for the sake of names. The numbers are the contract; the
adapter spells out which is which.
"""

import struct


class DecodeError(ValueError):
    """The bytes are not a well-formed message."""


VARINT = 0
FIXED64 = 1
LENGTH = 2
FIXED32 = 5


def _varint(buf, i):
    value = 0
    shift = 0
    while True:
        if i >= len(buf):
            raise DecodeError('message ends inside a varint')
        byte = buf[i]
        i += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, i
        shift += 7
        if shift > 63:
            raise DecodeError('varint longer than 64 bits')


def fields(buf):
    """
    Yield (field number, wire type, value) for each field in one message.

    A varint comes back as an int; everything else as the raw bytes, which the
    caller reads as a nested message, text or a float as its schema says.
    """
    i = 0
    n = len(buf)
    while i < n:
        tag, i = _varint(buf, i)
        number, wire = tag >> 3, tag & 7
        if number == 0:
            raise DecodeError('field number 0')
        if wire == VARINT:
            value, i = _varint(buf, i)
        elif wire == FIXED64:
            value, i = buf[i:i + 8], i + 8
        elif wire == LENGTH:
            length, i = _varint(buf, i)
            value, i = buf[i:i + length], i + length
        elif wire == FIXED32:
            value, i = buf[i:i + 4], i + 4
        else:
            raise DecodeError(f'wire type {wire} is not used by GTFS-Realtime')
        if i > n:
            raise DecodeError('message ends inside a field')
        yield number, wire, value


def as_float(raw):
    """A `float` field (fixed32)."""
    return struct.unpack('<f', raw)[0]


def as_text(raw):
    return bytes(raw).decode('utf-8', 'replace')
