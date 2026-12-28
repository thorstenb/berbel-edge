"""Shared helpers for Berbel test suite.

Some sample frames captured, builders that vary single bytes of
them, a fake Bluetooth client that records writes, and injection
helpers that deliver frames the way an indication would.

No Home Assistant imports, so the plain protocol tests can use them.

"""

from berbel_ble import BerbelDevice
from berbel_ble.const import (
    CHAR_COMMAND,
    COMMAND_RELEASE,
)

ADDRESS = "9C:9E:FF:FF:FF:FF"

# Some real-world mid-travel capture from berbel-info.md
FRAME_TEMPLATE = bytes.fromhex(
    "02:83:00:00:a8:00:00:00:05:5c:ff:60:00:ff:00:00:00:00:01:"
    "00:00:00:00:00:00:00:00:00:00:00:00".replace(":", "")
)

# A real settings frame from the capture, with the down light set to a cold temperature.
SETTINGS_FRAME = bytes.fromhex(
    "4f:90:00:00:00:00:1a:ff:23:00:00:00:00:00:00:00:00:01:"
    "00:00:00:00:00:00:00:00".replace(":", "")
)


class FakeBLEDevice:
    """The two attributes of a BLEDevice that BerbelDevice reads."""

    def __init__(self) -> None:
        self.address = ADDRESS
        self.name = "SKE_P"


class FakeClient:
    """A connected Bluetooth client that records every GATT write. Use respond
    callbacks to simulate Berbel device answers."""

    def __init__(self) -> None:
        self.is_connected = True
        self.writes: list[tuple[str, bytes]] = []
        self.respond = None
        self.stopped_notifications: list[str] = []

    async def write_gatt_char(self, characteristic, data, response=False):
        self.writes.append((characteristic, bytes(data)))
        if self.respond is not None:
            self.respond(characteristic, bytes(data))

    async def stop_notify(self, characteristic):
        self.stopped_notifications.append(characteristic)

    async def disconnect(self):
        self.is_connected = False


def frame_with(original: bytes, changes: dict[int, int]) -> bytes:
    """The original frame with the given byte changes applied."""
    data = bytearray(original)
    for offset, value in changes.items():
        data[offset] = value
    return bytes(data)


def frame(motion: int, position: int, changes: dict[int, int] | None = None) -> bytes:
    return frame_with(FRAME_TEMPLATE, {0: motion, 1: position, **(changes or {})})


def inject(device: BerbelDevice, data: bytes) -> None:
    """Deliver a main state frame the way a Bluetooth indication would."""
    device._on_state_indication(None, bytearray(data))


def inject_settings(device: BerbelDevice, data: bytes) -> None:
    """Deliver a settings frame the way a Bluetooth indication would."""
    device._on_settings_indication(None, bytearray(data))


def press_writes(*codes: int) -> list[tuple[str, bytes]]:
    """The GATT writes a sequence of button presses: each command code is
    written to the command characteristic - followed by a release command."""
    writes = []
    for code in codes:
        writes.append((CHAR_COMMAND, bytes([0x00, code])))
        writes.append((CHAR_COMMAND, bytes([0x00, COMMAND_RELEASE])))
    return writes
