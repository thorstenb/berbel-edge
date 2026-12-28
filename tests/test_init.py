"""Config entry setup and teardown tests for the Berbel Skyline integration.

These tests need Home Assistant and its custom-component test plugin.
"""

import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from berbel_ble import LiftMotion
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry

from custom_components.berbel.berbel_ble import BerbelDevice
from custom_components.berbel.const import CONF_LIFT_BOTTOM_RAW, CONF_LIFT_TOP_RAW

from .common import ADDRESS, FakeBLEDevice, frame, inject
from .ha_setup import hood_entity_id, make_entry, setup_hood


@pytest.fixture(autouse=True)
def load_custom_integrations(enable_custom_integrations, mock_bluetooth):
    """Let Home Assistant find the integration and set up bluetooth without a radio."""
    yield


async def test_setup_creates_the_entities_and_unload_stops_the_device(
    hass: HomeAssistant,
) -> None:
    """A loaded entry has the lift, fan and light entities, and unloading it
    disconnects from the hood."""
    harness = await setup_hood(hass)
    assert harness.entry.state is ConfigEntryState.LOADED
    for platform, suffix in (
        ("cover", "lift"),
        ("fan", "fan"),
        ("light", "down_light"),
        ("light", "top_light"),
        ("light", "effect_light"),
    ):
        assert hass.states.get(hood_entity_id(hass, platform, suffix)) is not None

    assert await hass.config_entries.async_unload(harness.entry.entry_id)
    await hass.async_block_till_done()
    assert harness.entry.state is ConfigEntryState.NOT_LOADED
    assert harness.device._started is False
    assert not harness.device.available


async def test_device_registry_entry_describes_the_hood(hass: HomeAssistant) -> None:
    """The hood appears in the device registry under its Bluetooth address, with a
    fallback name while the hood's own name is still unread."""
    await setup_hood(hass)
    registry = device_registry.async_get(hass)
    entry = registry.async_get_device(
        connections={(device_registry.CONNECTION_BLUETOOTH, ADDRESS)}
    )
    assert entry is not None
    assert entry.name == "Berbel hood"
    assert entry.manufacturer == "Berbel"


async def test_setup_retries_while_the_hood_is_not_seen(hass: HomeAssistant) -> None:
    """Setup is retried while no Bluetooth scanner sees the hood."""
    entry = make_entry()
    entry.add_to_hass(hass)
    with (
        patch("custom_components.berbel.close_stale_connections_by_address"),
        patch(
            "custom_components.berbel.bluetooth.async_ble_device_from_address",
            return_value=None,
        ),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_retries_when_the_connection_fails(hass: HomeAssistant) -> None:
    """Setup is retried when connecting to the hood fails, and the half-started
    device is stopped."""
    entry = make_entry()
    entry.add_to_hass(hass)

    async def failing_start(self) -> None:
        raise OSError("connection refused")

    with (
        patch("custom_components.berbel.close_stale_connections_by_address"),
        patch(
            "custom_components.berbel.bluetooth.async_ble_device_from_address",
            return_value=FakeBLEDevice(),
        ),
        patch.object(BerbelDevice, "start", failing_start),
        patch.object(BerbelDevice, "stop") as stop,
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert stop.await_count == 1


async def test_a_fresh_advertisement_replaces_the_ble_device(
    hass: HomeAssistant,
) -> None:
    """An advertisement updates the device, so the next reconnect goes through the
    scanner that saw the hood most recently."""
    harness = await setup_hood(hass)
    fresh = FakeBLEDevice()
    harness.advertisement_callback(SimpleNamespace(device=fresh), object())
    assert harness.device._ble_device is fresh


async def test_losing_every_scanner_is_logged(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """When no scanner sees the hood any more, a debug line records it."""
    harness = await setup_hood(hass)
    with caplog.at_level(logging.DEBUG, logger="custom_components.berbel"):
        harness.unavailable_callback(SimpleNamespace(address=ADDRESS))
    assert ADDRESS in caplog.text


async def test_observed_end_stops_are_persisted_in_the_options(
    hass: HomeAssistant,
) -> None:
    """A lift end stop observed at runtime lands in the entry options, so the
    calibration survives a restart."""
    harness = await setup_hood(
        hass, options={CONF_LIFT_TOP_RAW: 0x4F, CONF_LIFT_BOTTOM_RAW: 0x91}
    )
    inject(harness.device, frame(LiftMotion.IDLE_TOP, 0x52))
    await hass.async_block_till_done()
    assert harness.entry.options[CONF_LIFT_TOP_RAW] == 0x52
    assert harness.entry.options[CONF_LIFT_BOTTOM_RAW] == 0x91


async def test_home_assistant_stop_disconnects_the_hood(hass: HomeAssistant) -> None:
    """The device disconnects cleanly when Home Assistant shuts down."""
    harness = await setup_hood(hass)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    assert harness.device._started is False
    assert not harness.device.available


async def test_removing_the_entry_frees_the_address_for_discovery(
    hass: HomeAssistant,
) -> None:
    """Removing the entry lets the hood be discovered again."""
    harness = await setup_hood(hass)
    with patch(
        "custom_components.berbel.bluetooth.async_rediscover_address"
    ) as rediscover:
        await hass.config_entries.async_remove(harness.entry.entry_id)
        await hass.async_block_till_done()
    rediscover.assert_called_once_with(hass, ADDRESS)


async def test_entities_become_unavailable_when_the_connection_drops(
    hass: HomeAssistant,
) -> None:
    """Every entity reports unavailable while the connection to the hood is down."""
    harness = await setup_hood(hass)
    entity_id = hood_entity_id(hass, "cover", "lift")
    assert hass.states.get(entity_id).state != STATE_UNAVAILABLE
    harness.client.is_connected = False
    harness.device._set_available(False)
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
