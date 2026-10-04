from __future__ import annotations

import asyncio

import pytest
from nacl.exceptions import CryptoError
from nacl.public import PublicKey
from nacl.signing import SigningKey

from iron_front.common.crypto import (
    HEADER,
    MAX_SEALED_FRAME_SIZE,
    SecureChannel,
    generate_keypair,
    perform_client_handshake,
    perform_handshake,
    perform_server_handshake,
    read_sealed_frame,
    seal_frame,
)
from iron_front.common.protocol import FrameTooLargeError, Intent, decode, encode


def test_generate_keypair_returns_fresh_distinct_keys():
    a = generate_keypair()
    b = generate_keypair()
    assert bytes(a) != bytes(b)


def test_seal_unseal_round_trip():
    alice = generate_keypair()
    bob = generate_keypair()
    channel_a = SecureChannel(alice, bob.public_key)
    channel_b = SecureChannel(bob, alice.public_key)

    ciphertext = channel_a.seal(b"hello world")
    assert channel_b.unseal(ciphertext) == b"hello world"


def test_ciphertext_is_not_plaintext():
    alice = generate_keypair()
    bob = generate_keypair()
    channel_a = SecureChannel(alice, bob.public_key)
    ciphertext = channel_a.seal(b"a secret message")
    assert b"a secret message" not in ciphertext


def test_each_seal_call_uses_a_fresh_nonce():
    alice = generate_keypair()
    bob = generate_keypair()
    channel_a = SecureChannel(alice, bob.public_key)
    c1 = channel_a.seal(b"same message")
    c2 = channel_a.seal(b"same message")
    assert c1 != c2  # different nonce each call, even for identical plaintext


def test_wrong_key_cannot_decrypt():
    alice = generate_keypair()
    bob = generate_keypair()
    eve = generate_keypair()
    channel_a = SecureChannel(alice, bob.public_key)
    channel_eve = SecureChannel(eve, alice.public_key)  # wrong pairing

    ciphertext = channel_a.seal(b"for bob's eyes only")
    with pytest.raises(CryptoError):
        channel_eve.unseal(ciphertext)


def test_tampered_ciphertext_is_rejected():
    alice = generate_keypair()
    bob = generate_keypair()
    channel_a = SecureChannel(alice, bob.public_key)
    channel_b = SecureChannel(bob, alice.public_key)

    ciphertext = bytearray(channel_a.seal(b"integrity matters"))
    ciphertext[-1] ^= 0xFF  # flip a bit near the end
    with pytest.raises(CryptoError):
        channel_b.unseal(bytes(ciphertext))


class TestHandshakeAndSealedFrames:
    @pytest.fixture
    async def loopback_pair(self):
        server_side: list[tuple] = []
        server_started = asyncio.Event()

        async def on_connect(reader, writer):
            server_side.append((reader, writer))
            server_started.set()

        server = await asyncio.start_server(on_connect, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        client_reader, client_writer = await asyncio.open_connection("127.0.0.1", port)
        await server_started.wait()
        server_reader, server_writer = server_side[0]
        yield (client_reader, client_writer), (server_reader, server_writer)
        client_writer.close()
        server_writer.close()
        server.close()
        await server.wait_closed()

    async def test_handshake_produces_matching_channels(self, loopback_pair):
        (c_reader, c_writer), (s_reader, s_writer) = loopback_pair
        client_key = generate_keypair()
        server_key = generate_keypair()

        client_channel, server_channel = await asyncio.gather(
            perform_handshake(c_reader, c_writer, client_key),
            perform_handshake(s_reader, s_writer, server_key),
        )

        ciphertext = client_channel.seal(b"ping")
        assert server_channel.unseal(ciphertext) == b"ping"

    async def test_authenticated_handshake_verifies_pinned_server(self, loopback_pair):
        (c_reader, c_writer), (s_reader, s_writer) = loopback_pair
        signing_key = SigningKey.generate()
        client_channel, server_channel = await asyncio.gather(
            perform_client_handshake(
                c_reader, c_writer, generate_keypair(), signing_key.verify_key
            ),
            perform_server_handshake(s_reader, s_writer, generate_keypair(), signing_key),
        )
        assert server_channel.unseal(client_channel.seal(b"authenticated")) == b"authenticated"

    async def test_authenticated_handshake_rejects_wrong_pin(self, loopback_pair):
        (c_reader, c_writer), (s_reader, s_writer) = loopback_pair
        server_key = SigningKey.generate()
        results = await asyncio.gather(
            perform_client_handshake(
                c_reader, c_writer, generate_keypair(), SigningKey.generate().verify_key
            ),
            perform_server_handshake(s_reader, s_writer, generate_keypair(), server_key),
            return_exceptions=True,
        )
        assert isinstance(results[0], CryptoError)

    async def test_sealed_protocol_message_round_trips(self, loopback_pair):
        (c_reader, c_writer), (s_reader, s_writer) = loopback_pair
        client_key, server_key = generate_keypair(), generate_keypair()
        client_channel, server_channel = await asyncio.gather(
            perform_handshake(c_reader, c_writer, client_key),
            perform_handshake(s_reader, s_writer, server_key),
        )

        message = Intent(kind="move", data={"dx": 1.0, "dy": 0.0})
        plaintext_frame = encode(message)
        c_writer.write(seal_frame(plaintext_frame, client_channel))
        await c_writer.drain()

        received_plaintext = await read_sealed_frame(s_reader, server_channel)
        assert received_plaintext is not None
        decoded = decode(received_plaintext[4:])  # strip inner length prefix
        assert decoded == message

    async def test_read_sealed_frame_returns_none_on_eof(self, loopback_pair):
        (c_reader, c_writer), (s_reader, s_writer) = loopback_pair
        client_key, server_key = generate_keypair(), generate_keypair()
        _, server_channel = await asyncio.gather(
            perform_handshake(c_reader, c_writer, client_key),
            perform_handshake(s_reader, s_writer, server_key),
        )
        c_writer.close()
        result = await read_sealed_frame(s_reader, server_channel)
        assert result is None

    async def test_read_sealed_frame_rejects_tampered_data(self, loopback_pair):
        (c_reader, c_writer), (s_reader, s_writer) = loopback_pair
        client_key, server_key = generate_keypair(), generate_keypair()
        client_channel, server_channel = await asyncio.gather(
            perform_handshake(c_reader, c_writer, client_key),
            perform_handshake(s_reader, s_writer, server_key),
        )

        frame = bytearray(seal_frame(encode(Intent(kind="fire")), client_channel))
        frame[-1] ^= 0xFF
        c_writer.write(bytes(frame))
        await c_writer.drain()

        result = await read_sealed_frame(s_reader, server_channel)
        assert result is None  # rejected, not raised -- caller sees a clean failure

    async def test_read_sealed_frame_rejects_oversized_frame_before_buffering(
        self, loopback_pair
    ):
        (c_reader, _), (_, s_writer) = loopback_pair
        local_key, peer_key = generate_keypair(), generate_keypair()
        channel = SecureChannel(local_key, peer_key.public_key)
        s_writer.write(HEADER.pack(MAX_SEALED_FRAME_SIZE + 1))
        await s_writer.drain()

        with pytest.raises(FrameTooLargeError):
            await read_sealed_frame(c_reader, channel)


def test_public_key_is_32_bytes():
    key = generate_keypair()
    assert len(bytes(key.public_key)) == 32


def test_channel_works_with_public_key_reconstructed_from_wire_bytes():
    # mirrors what perform_handshake does with the 32 bytes read off the wire
    alice = generate_keypair()
    bob = generate_keypair()
    bob_public_from_wire = PublicKey(bytes(bob.public_key))

    channel_a = SecureChannel(alice, bob_public_from_wire)
    channel_b = SecureChannel(bob, alice.public_key)
    assert channel_b.unseal(channel_a.seal(b"round trip")) == b"round trip"
