"""Tests integration inside a trial Home Assistant instance.

Go through the real async_setup_entry with the Bluetooth helpers
patched out. Entry then builds a real BerbelDevice whose start method
is replaced: instead of a radio it gets a fake client that echoes
every frame write back as an indication, and answers every command
write with the current state frame, the way the hood would confirm
writes.

"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any
from unittest.mock import Mock, patch

from berbel_ble import LiftMotion
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.berbel.berbel_ble import BerbelDevice
from custom_components.berbel.berbel_ble.const import (
    CHAR_COMMAND,
    CHAR_MAIN_STATE,
    CHAR_SETTINGS,
)
from custom_components.berbel.const import DOMAIN

from .common import (
    ADDRESS,
    SETTINGS_FRAME,
    FakeBLEDevice,
    FakeClient,
    frame,
    inject,
    inject_settings,
)

DEFAULT_STATE_FRAME = frame(LiftMotion.STOPPED, 0x83)


@dataclass
class HoodHarness:
    """One configured hood: the entry, its device and fake client, and the
    Bluetooth callbacks that setup registered."""

    entry: MockConfigEntry
    device: BerbelDevice
    client: FakeClient
    advertisement_callback: Any
    unavailable_callback: Any


def make_entry(options: dict | None = None) -> MockConfigEntry:
    """A config entry for the test hood, not yet added to Home Assistant."""
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS.upper(),
        data={CONF_ADDRESS: ADDRESS},
        options=options or {},
        title="SKE_P",
    )


async def fake_start(self: BerbelDevice) -> None:
    """Bring the device up on a fake client instead of a radio connection."""
    self._started = True
    self._loop = asyncio.get_running_loop()
    client = FakeClient()

    def respond(characteristic: str, data: bytes) -> None:
        if characteristic == CHAR_MAIN_STATE:
            inject(self, data)
        elif characteristic == CHAR_SETTINGS:
            inject_settings(self, data)
        elif characteristic == CHAR_COMMAND and self._state is not None:
            inject(self, self._state.raw)

    client.respond = respond
    self._client = client
    self._set_available(True)


async def setup_hood(
    hass: HomeAssistant,
    *,
    state_frame: bytes | None = DEFAULT_STATE_FRAME,
    settings_frame: bytes | None = SETTINGS_FRAME,
    options: dict | None = None,
) -> HoodHarness:
    """Set up a hood entry and deliver the given initial frames. A frame given
    as None is withheld, so the entities see a hood that has not reported yet."""
    entry = make_entry(options)
    entry.add_to_hass(hass)
    captured: dict[str, Any] = {}

    def register_callback(hass_, callback, matcher, mode):
        captured["advertisement"] = callback
        return Mock()

    def track_unavailable(hass_, callback, address, connectable):
        captured["unavailable"] = callback
        return Mock()

    with (
        patch("custom_components.berbel.close_stale_connections_by_address"),
        patch(
            "custom_components.berbel.bluetooth.async_ble_device_from_address",
            return_value=FakeBLEDevice(),
        ),
        patch(
            "custom_components.berbel.bluetooth.async_register_callback",
            side_effect=register_callback,
        ),
        patch(
            "custom_components.berbel.bluetooth.async_track_unavailable",
            side_effect=track_unavailable,
        ),
        patch.object(BerbelDevice, "start", fake_start),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    device = entry.runtime_data
    if state_frame is not None:
        inject(device, state_frame)
    if settings_frame is not None:
        inject_settings(device, settings_frame)
    await hass.async_block_till_done()
    return HoodHarness(
        entry,
        device,
        device._client,
        captured["advertisement"],
        captured["unavailable"],
    )


def hood_entity_id(hass: HomeAssistant, platform: str, unique_id_suffix: str) -> str:
    """Look an entity of the test hood up by its unique id."""
    registry = entity_registry.async_get(hass)
    entity_id = registry.async_get_entity_id(
        platform, DOMAIN, f"{ADDRESS}_{unique_id_suffix}"
    )
    assert entity_id is not None
    return entity_id
