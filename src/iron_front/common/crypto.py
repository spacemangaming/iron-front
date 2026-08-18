"""NaCl-based per-session transport encryption (Phase 1.12).

Fresh keys only -- never reuse a key from the reference tree (one was
found leaked into git history, see IMPLEMENTATION_PLAN.md §7; confirmed
unused/dead, but the rule stands regardless).

Not yet wired into the live server/client as the default transport --
see IMPLEMENTATION_PLAN.md's Phase 1.12 note for why (integration would
touch every message call-site across the e2e test suite; this module is
complete and tested, ready to wire in as a follow-up).
"""
from __future__ import annotations

import asyncio
import struct

from nacl.exceptions import CryptoError
from nacl.public import Box, PrivateKey, PublicKey

HEADER = struct.Struct(">I")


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
        ciphertext = await reader.readexactly(length)
    except asyncio.IncompleteReadError:
        return None
    try:
        return channel.unseal(ciphertext)
    except CryptoError:
        return None
