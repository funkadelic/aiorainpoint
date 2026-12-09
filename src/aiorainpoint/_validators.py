"""
Validation functions for RainPoint API.

This module contains functions for validating payloads, extracting data,
and performing common validation operations.
"""

import logging

from ._utils import STA_BAT_FIELD, _find_field_value

_LOGGER = logging.getLogger(__name__)


def _validate_payload(raw: str, expected_length: int) -> bytes:
    """Validate and parse a hex payload."""
    if "#" not in raw:
        raise ValueError("Payload missing '#' separator")

    prefix, hex_data = raw.split("#", 1)

    if prefix != "10":
        raise ValueError(f"Expected prefix '10', got a {len(prefix)}-character prefix")

    b = bytes.fromhex(hex_data)

    if len(b) < expected_length:
        raise ValueError(f"Expected at least {expected_length} bytes, got {len(b)}")

    # Allow payloads longer than expected (some devices send extra data)
    if len(b) > expected_length * 2:  # Reasonable upper limit
        raise ValueError(f"Payload too long: expected max {expected_length * 2} bytes, got {len(b)}")

    return b


def _validate_tag(b: bytes, offset: int, expected: int, device_name: str) -> None:
    """Raise ValueError naming the device when b[offset] is not `expected`."""
    actual = b[offset]
    if actual != expected:
        raise ValueError(f"{device_name}: Expected tag 0x{expected:02X} at offset {offset}, got 0x{actual:02X}")


def _extract_rssi(b: bytes) -> int:
    """Extract RSSI from payload bytes."""
    rssi_raw = b[1]
    return rssi_raw if rssi_raw < 128 else rssi_raw - 256


def _extract_battery_flag(b: bytes, *, dp_id_prefixed: bool = False) -> int | None:
    """Return the raw STA_BAT value of a frame, or None when it carries none.

    STA_BAT is a single byte located structurally, not by offset. The previous
    extraction read a two-byte word at a fixed offset and mapped it through a
    0x0FF6..0x0FFF ladder; those words are the extended-type header of whatever
    datapoint ends the frame (0x0FFF is STA_REPTIME, 0x0FFD is STA_EVTIME2, and
    so on down to 0x0FF6), so the ladder tracked the trailing datapoint's type
    rather than charge, and every captured frame we hold decoded as 100%.
    """
    value_bytes = _find_field_value(b, STA_BAT_FIELD, dp_id_prefixed=dp_id_prefixed)
    if not value_bytes:
        return None
    return value_bytes[0] & 0xFF


# STA_BAT 2 is the low-battery condition, established by replacing the cells
# rather than by correlation alone. A live HTV245FRF held 2 for 4h44m and
# read 1 on its first report after fresh batteries went in, 2026-09-09 22:37
# PDT, with nothing else about the device changed. Before that, all 17 of the
# cloud's own low-battery events (event/list code 143) had landed on a poll
# reading 2 and none on a poll reading 1.
#
# 1 is the only value proven to mean a healthy cell, so it is the only one
# this reads as normal, and an unobserved value must not become an affirmative
# "not low" on a reading people build battery alerts against.
#
# 3 is too low to operate: an HTV213FRF read 2, then 3, then 1 after fresh
# cells while the app showed "Battery too low to operate" (reported 2026-11-30).
# Applied to every model because STA_BAT is the same field on every frame, and
# an HTV113FRF reads 1 on fresh cells.
_BATTERY_FLAG_NOT_LOW = 1
_BATTERY_FLAG_LOW = 2
_BATTERY_FLAG_TOO_LOW = 3


def battery_flag_to_percent(flag: int | None) -> int | None:
    """Map a raw STA_BAT flag to a percentage, or None when unproven.

    No capture pairs a flag with a charge level, so no flag earns a measured
    percentage: a wrong number would be indistinguishable from a real one.
    Only the proven-healthy flag reads as full, which is the same value
    battery_flag_is_low answers not-low on: the two read one byte and may not
    disagree about it.
    """
    return 100 if flag == _BATTERY_FLAG_NOT_LOW else None


_BATTERY_FLAG_STATES: dict[int | None, str] = {
    _BATTERY_FLAG_NOT_LOW: "ok",
    _BATTERY_FLAG_LOW: "low",
    _BATTERY_FLAG_TOO_LOW: "too_low_to_operate",
}
# The state keys in flag order, for a Home Assistant enum sensor's options list.
BATTERY_FLAG_STATES: tuple[str, ...] = tuple(_BATTERY_FLAG_STATES.values())


def battery_flag_is_low(flag: int | None) -> bool | None:
    """Map a raw STA_BAT flag to low/normal, or None when unproven. Flags 2 and 3 both count as low."""
    state = battery_flag_state(flag)
    return None if state is None else state != _BATTERY_FLAG_STATES[_BATTERY_FLAG_NOT_LOW]


def battery_flag_state(flag: int | None) -> str | None:
    """Map a raw STA_BAT flag to a state key, or None when unproven."""
    return _BATTERY_FLAG_STATES.get(flag)
