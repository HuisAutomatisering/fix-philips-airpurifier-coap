"""Tests for the encryption of the Philips protocol."""

import pytest

from custom_components.philips_airpurifier_local.encryption import (
    DecryptError,
    decrypt,
    encrypt,
    next_counter,
)

# Reference messages made with the original aioairctrl library: previous counter,
# text, encrypted message. The devices understand exactly this format.
REFERENCE_MESSAGES = [
    (
        "00000000",
        '{"state":{"reported":{"pwr":"1"}}}',
        "000000018D98872A82E9B8F5111AC1F268DC66452A13D2D2D5D45101E5D4BDAE"
        "F2952C4D25B673EAD74B5BEBEE203C21A294BAED4E65B13F1DEB7B0AD3DF36DC"
        "263000B9A4ACB2E1BE5D857CBF415A2EC8DA580A",
    ),
    (
        "A1B2C3D4",
        "16 bytes of text",
        "A1B2C3D5BC3C5854A2E6EA930EAE4B6F2A3D96FC88104F83E353878842070D8D"
        "9C11C557435FD1AEE3E63CCBE3F0C5DDD78B5AD68F7B14F2C9C99E2219086CA3"
        "D7088E05",
    ),
    (
        "FFFFFFFF",
        "Woonkamer – ünïcode",
        "00000000D1EE5EA8895244BA3024066D4326EACC710B65A713AAB58489D29405"
        "5A7F4BE9A87976E72505AE76FA396D53BB6A5CC1757002661974623BAB970E72"
        "2F09CB7A",
    ),
]


@pytest.mark.parametrize(("previous", "text", "message"), REFERENCE_MESSAGES)
def test_reference_messages(previous: str, text: str, message: str) -> None:
    """Messages are exactly the same as those of the original library."""
    assert encrypt(next_counter(previous), text) == message
    assert decrypt(message) == text


def test_counter_wraps() -> None:
    """The counter stays 8 characters long and starts again after the last value."""
    assert next_counter("00000009") == "0000000A"
    assert next_counter("FFFFFFFF") == "00000000"


def test_damaged_messages_are_refused() -> None:
    """Damaged, incomplete and empty messages give one clear error."""
    message = REFERENCE_MESSAGES[0][2]
    changed = "0" if message[20] != "0" else "1"
    for damaged in (message[:20] + changed + message[21:], message[:-1], message[:30], ""):
        with pytest.raises(DecryptError):
            decrypt(damaged)
