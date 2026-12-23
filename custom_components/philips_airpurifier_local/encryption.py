"""Encryption of the Philips CoAP protocol.

An encrypted message is plain text in uppercase hex:

    [counter: 8 characters][AES data][SHA-256 checksum: 64 characters]

The counter goes up with every message. Together with a fixed, publicly known
prefix it gives the AES key and start value for that one message. This keeps
the messages readable for the device, it is not real protection: see "Security
and network" in the README.

Adapted from kongo09's aioairctrl, MIT License, Copyright (c) 2020 betaboon,
2026 kongo09. See LICENSE.txt in this folder.
"""

from __future__ import annotations

import hashlib

from cryptography.hazmat.primitives.ciphers import Cipher
from cryptography.hazmat.primitives.ciphers.algorithms import AES
from cryptography.hazmat.primitives.ciphers.modes import CBC
from cryptography.hazmat.primitives.padding import PKCS7

# fixed by the protocol, the same for every Philips device
PROTOCOL_PREFIX = "JiangPan"
COUNTER_LENGTH = 8
CHECKSUM_LENGTH = 64


class DecryptError(ValueError):
    """Error to indicate that a message from the device is damaged or incomplete."""


def _cipher(counter: str) -> Cipher[CBC]:
    """Return the AES cipher for the message with this counter."""
    # MD5 is prescribed by the device's protocol, there is no alternative
    digest = hashlib.md5((PROTOCOL_PREFIX + counter).encode(), usedforsecurity=False)
    key_and_start = digest.hexdigest().upper().encode()
    return Cipher(AES(key_and_start[:16]), CBC(key_and_start[16:]))


def _checksum(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest().upper()


def encrypt(counter: str, text: str) -> str:
    """Return the encrypted message for a text."""
    padder = PKCS7(AES.block_size).padder()
    padded = padder.update(text.encode()) + padder.finalize()
    encryptor = _cipher(counter).encryptor()
    message = counter + (encryptor.update(padded) + encryptor.finalize()).hex().upper()
    return message + _checksum(message)


def decrypt(message: str) -> str:
    """Return the text of an encrypted message."""
    content, checksum = message[:-CHECKSUM_LENGTH], message[-CHECKSUM_LENGTH:]
    if checksum != _checksum(content):
        raise DecryptError("checksum of the message is not correct")
    counter, data = content[:COUNTER_LENGTH], content[COUNTER_LENGTH:]
    try:
        decryptor = _cipher(counter).decryptor()
        padded = decryptor.update(bytes.fromhex(data)) + decryptor.finalize()
        unpadder = PKCS7(AES.block_size).unpadder()
        return (unpadder.update(padded) + unpadder.finalize()).decode()
    except ValueError as ex:
        raise DecryptError("message cannot be decrypted") from ex


def next_counter(counter: str) -> str:
    """Return the counter for the next message; after FFFFFFFF it starts again at 0."""
    return f"{(int(counter, 16) + 1) % 0x100000000:08X}"
