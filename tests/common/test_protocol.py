from __future__ import annotations

import asyncio

import pytest

from iron_front.common.protocol import (
    HEADER,
    MAX_FRAME_SIZE,
    Announce,
    FrameTooLargeError,
    Intent,
    StateDelta,
    decode,
    encode,
    read_message,
)


def test_encode_decode_intent_round_trip():
    msg = Intent(kind="move", data={"dx": 1.0, "dy": -2.0})
    decoded = decode(encode(msg)[4:])
    assert decoded == msg


def test_encode_decode_state_delta_round_trip():
    msg = StateDelta(entities=[{"id": 1, "x": 0.0}], events=[{"type": "damage", "amount": 10}])
    decoded = decode(encode(msg)[4:])
    assert decoded == msg


def test_encode_decode_announce_round_trip():
    msg = Announce(kind="kill_feed", text="Alice killed Bob", priority="high")
    decoded = decode(encode(msg)[4:])
    assert decoded == msg


def test_length_prefix_matches_body():
    import struct

    msg = Intent(kind="fire")
    wire = encode(msg)
    (length,) = struct.unpack(">I", wire[:4])
    assert length == len(wire) - 4


@pytest.mark.asyncio
async def test_read_message_over_stream_reader():
    msg = StateDelta(entities=[{"id": 1}])
    wire = encode(msg)

    reader = asyncio.StreamReader()
    reader.feed_data(wire)
    reader.feed_eof()

    result = await read_message(reader)
    assert result == msg


@pytest.mark.asyncio
async def test_read_message_returns_none_on_eof():
    reader = asyncio.StreamReader()
    reader.feed_eof()

    result = await read_message(reader)
    assert result is None


@pytest.mark.asyncio
async def test_read_message_rejects_oversized_frame_before_buffering():
    reader = asyncio.StreamReader()
    reader.feed_data(HEADER.pack(MAX_FRAME_SIZE + 1))

    with pytest.raises(FrameTooLargeError):
        await read_message(reader)
