"""NaCl-based per-session transport encryption (Phase 1.12).

Fresh keys only -- never reuse a key from the reference tree (one was
found leaked into git history, see IMPLEMENTATION_PLAN.md §7; confirmed
unused/dead, but the rule stands regardless).

Wired in as the default transport (server/main.py, client/ui/shell.py,
client/game/session.py): the handshake runs immediately after TCP
connect, before any protocol message -- including register/login, which
carry passwords in cleartext otherwise.
"""
from __future__ import annotations

import asyncio
import os
import struct
from functools import lru_cache

from nacl.exceptions import BadSignatureError, CryptoError
from nacl.public import Box, PrivateKey, PublicKey
from nacl.signing import SigningKey, VerifyKey

from iron_front.common.protocol import MAX_FRAME_SIZE, FrameTooLargeError, Message, decode, encode

HEADER = struct.Struct(">I")
MAX_SEALED_FRAME_SIZE = MAX_FRAME_SIZE + 128
_SERVER_PROOF_CONTEXT = b"iron-front-server-v1\0"


def generate_keypair() -> PrivateKey:
    """A fresh Curve25519 keypair. Call once per connection (ephemeral,
    discarded after) for forward secrecy -- never persisted or reused."""
    return PrivateKey.generate()


class SecureChannel:
    """Wraps a NaCl Box (authenticated public-key encryption) for one
    connection's lifetime."""

    def __init__(self, my_private_key: PrivateKey, their_public_key: PublicKey) -> None:
        self._box = Box(my_private_key, their_public_key)

    def seal(self, plaintext: bytes) -> bytes:
        """Nonce is generated fresh internally by PyNaCl per call and
        prepended to the returned ciphertext -- never reused."""
        return bytes(self._box.encrypt(plaintext))

    def unseal(self, ciphertext: bytes) -> bytes:
        """Raises nacl.exceptions.CryptoError if the ciphertext was
        tampered with or encrypted for a different keypair."""
        return self._box.decrypt(ciphertext)


async def perform_handshake(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, my_private_key: PrivateKey
) -> SecureChannel:
    """Exchange raw public keys (each is exactly 32 bytes for Curve25519)
    over an already-connected stream, then derive a SecureChannel."""
    writer.write(bytes(my_private_key.public_key))
    await writer.drain()
    their_public_bytes = await reader.readexactly(32)
    return SecureChannel(my_private_key, PublicKey(their_public_bytes))


@lru_cache(maxsize=1)
def server_signing_key_from_env() -> SigningKey:
    """Load the server identity seed, or create an ephemeral development identity."""
    seed = os.environ.get("IRON_FRONT_SERVER_SIGNING_SEED", "").strip()
    if seed:
        try:
            return SigningKey(bytes.fromhex(seed))
        except ValueError as exc:
            raise ValueError("IRON_FRONT_SERVER_SIGNING_SEED must be 64 hex characters") from exc
    return SigningKey.generate()


def trusted_server_key_from_env() -> VerifyKey | None:
    value = os.environ.get("IRON_FRONT_SERVER_PUBKEY", "").strip()
    if not value:
        return None
    try:
        return VerifyKey(bytes.fromhex(value))
    except ValueError as exc:
        raise ValueError("IRON_FRONT_SERVER_PUBKEY must be 64 hex characters") from exc


async def perform_server_handshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    my_private_key: PrivateKey,
    signing_key: SigningKey,
) -> SecureChannel:
    """Create a channel and prove ownership of the configured server identity."""
    client_public_bytes = await reader.readexactly(32)
    server_public_bytes = bytes(my_private_key.public_key)
    proof = signing_key.sign(
        _SERVER_PROOF_CONTEXT + server_public_bytes + client_public_bytes
    ).signature
    writer.write(server_public_bytes + bytes(signing_key.verify_key) + proof)
    await writer.drain()
    return SecureChannel(my_private_key, PublicKey(client_public_bytes))


async def perform_client_handshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    my_private_key: PrivateKey,
    trusted_server_key: VerifyKey | None = None,
) -> SecureChannel:
    """Create a channel and verify the server's signed ephemeral key.

    Production clients should set ``IRON_FRONT_SERVER_PUBKEY``. Passing
    ``None`` accepts the presented identity for local development only.
    """
    client_public_bytes = bytes(my_private_key.public_key)
    writer.write(client_public_bytes)
    await writer.drain()
    server_public_bytes = await reader.readexactly(32)
    presented_key = VerifyKey(await reader.readexactly(32))
    proof = await reader.readexactly(64)
    if trusted_server_key is not None and bytes(presented_key) != bytes(trusted_server_key):
        raise CryptoError("server identity does not match the pinned key")
    try:
        presented_key.verify(
            _SERVER_PROOF_CONTEXT + server_public_bytes + client_public_bytes,
            proof,
        )
    except BadSignatureError as exc:
        raise CryptoError("server handshake signature is invalid") from exc
    return SecureChannel(my_private_key, PublicKey(server_public_bytes))


def seal_frame(plaintext_frame: bytes, channel: SecureChannel) -> bytes:
    """Encrypt an already-framed (length-prefixed) plaintext blob -- e.g.
    the output of common/protocol.encode() -- and re-frame the resulting
    ciphertext with a new length prefix."""
    ciphertext = channel.seal(plaintext_frame)
    return HEADER.pack(len(ciphertext)) + ciphertext


async def read_sealed_frame(
    reader: asyncio.StreamReader, channel: SecureChannel
) -> bytes | None:
    """Read one sealed frame and return the decrypted plaintext (still
    itself a framed common/protocol blob -- pass to protocol.decode() after
    stripping its own 4-byte header). Returns None on clean EOF."""
    try:
        header = await reader.readexactly(HEADER.size)
        (length,) = HEADER.unpack(header)
        if length > MAX_SEALED_FRAME_SIZE:
            raise FrameTooLargeError(
                f"sealed frame length {length} exceeds {MAX_SEALED_FRAME_SIZE}"
            )
        ciphertext = await reader.readexactly(length)
    except asyncio.IncompleteReadError:
        return None
    try:
        return channel.unseal(ciphertext)
    except CryptoError:
        return None


async def send_secure_message(
    writer: asyncio.StreamWriter, message: Message, channel: SecureChannel
) -> None:
    """protocol.encode() + seal_frame(), combined -- the encrypted
    equivalent of `writer.write(encode(message)); await writer.drain()`."""
    writer.write(seal_frame(encode(message), channel))
    await writer.drain()


async def read_secure_message(
    reader: asyncio.StreamReader, channel: SecureChannel
) -> Message | None:
    """read_sealed_frame() + protocol.decode(), combined -- the encrypted
    equivalent of read_message(). Returns None on EOF or a rejected
    (tampered/wrong-key) frame."""
    plaintext_frame = await read_sealed_frame(reader, channel)
    if plaintext_frame is None:
        return None
    return decode(plaintext_frame[HEADER.size :])
