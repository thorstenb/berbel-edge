"""Fan entity tests for the Berbel Skyline integration.

These tests need Home Assistant and its custom-component test plugin.
"""

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from berbel_ble import LiftMotion
from berbel_ble.const import (
    COMMAND_FAN_BOOST,
    COMMAND_FAN_LEVEL_1,
    COMMAND_FAN_LEVEL_3,
    COMMAND_FAN_OFF,
    STATE_OFFSET_FAN_LEVEL,
    STATE_OFFSET_FAN_RUN_ON,
)
from homeassistant.components.fan import (
    ATTR_PERCENTAGE,
    ATTR_PRESET_MODE,
    SERVICE_SET_PERCENTAGE,
    SERVICE_SET_PRESET_MODE,
)
from homeassistant.const import (
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant

from .common import frame, inject, press_writes
from .ha_setup import hood_entity_id, setup_hood


@pytest.fixture(autouse=True)
def load_custom_integrations(enable_custom_integrations, mock_bluetooth):
    """Let Home Assistant find the integration and set up bluetooth without a radio."""
    yield


def fan_frame(level: int, run_on: bool = False) -> bytes:
    return frame(
        LiftMotion.STOPPED,
        0x83,
        {STATE_OFFSET_FAN_LEVEL: level, STATE_OFFSET_FAN_RUN_ON: int(run_on)},
    )


async def test_the_fan_reports_speed_and_presets(hass: HomeAssistant) -> None:
    """The three levels map onto percentages, the intensive level and the run-on
    shutoff show as preset modes, and level zero is off."""
    harness = await setup_hood(hass, state_frame=fan_frame(2))
    entity_id = hood_entity_id(hass, "fan", "fan")

    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_PERCENTAGE] == 66
    assert state.attributes[ATTR_PRESET_MODE] is None

    inject(harness.device, fan_frame(0))
    state = hass.states.get(entity_id)
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_PERCENTAGE] == 0

    inject(harness.device, fan_frame(4))
    state = hass.states.get(entity_id)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_PERCENTAGE] is None
    assert state.attributes[ATTR_PRESET_MODE] == "intensive"

    inject(harness.device, fan_frame(1, run_on=True))
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_PERCENTAGE] == 33
    assert state.attributes[ATTR_PRESET_MODE] == "run_on"


async def test_the_fan_is_unknown_before_the_first_frame(hass: HomeAssistant) -> None:
    await setup_hood(hass, state_frame=None, settings_frame=None)
    state = hass.states.get(hood_entity_id(hass, "fan", "fan"))
    assert state.state == STATE_UNKNOWN


async def test_turning_on_picks_the_requested_speed_or_preset(
    hass: HomeAssistant,
) -> None:
    """Turn on presses level one by default, the level that matches a requested
    percentage, or the intensive button for the preset."""
    harness = await setup_hood(hass, state_frame=fan_frame(0))
    entity_id = hood_entity_id(hass, "fan", "fan")

    await hass.services.async_call(
        "fan", SERVICE_TURN_ON, {"entity_id": entity_id}, blocking=True
    )
    assert harness.client.writes == press_writes(COMMAND_FAN_LEVEL_1)

    harness.client.writes.clear()
    await hass.services.async_call(
        "fan",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_PERCENTAGE: 100},
        blocking=True,
    )
    assert harness.client.writes == press_writes(COMMAND_FAN_LEVEL_3)

    harness.client.writes.clear()
    await hass.services.async_call(
        "fan",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_PRESET_MODE: "intensive"},
        blocking=True,
    )
    assert harness.client.writes == press_writes(COMMAND_FAN_BOOST)


async def test_zero_percent_switches_the_fan_off(hass: HomeAssistant) -> None:
    harness = await setup_hood(hass, state_frame=fan_frame(2))
    entity_id = hood_entity_id(hass, "fan", "fan")

    await hass.services.async_call(
        "fan",
        SERVICE_SET_PERCENTAGE,
        {"entity_id": entity_id, ATTR_PERCENTAGE: 0},
        blocking=True,
    )
    assert harness.client.writes == press_writes(COMMAND_FAN_OFF)


async def test_the_run_on_preset_presses_the_off_button_once(
    hass: HomeAssistant,
) -> None:
    """Selecting run-on gives a running fan one off press, which starts the delayed
    shutoff instead of stopping it."""
    harness = await setup_hood(hass, state_frame=fan_frame(2))
    entity_id = hood_entity_id(hass, "fan", "fan")

    await hass.services.async_call(
        "fan",
        SERVICE_SET_PRESET_MODE,
        {"entity_id": entity_id, ATTR_PRESET_MODE: "run_on"},
        blocking=True,
    )
    assert harness.client.writes == press_writes(COMMAND_FAN_OFF)


async def test_turning_off_ends_a_running_delayed_shutoff(hass: HomeAssistant) -> None:
    """Turn off presses the off button again when the hood still reports run-on
    after the first press, so the fan goes hard off."""
    harness = await setup_hood(hass, state_frame=fan_frame(1, run_on=True))
    entity_id = hood_entity_id(hass, "fan", "fan")

    await hass.services.async_call(
        "fan", SERVICE_TURN_OFF, {"entity_id": entity_id}, blocking=True
    )
    assert harness.client.writes == press_writes(COMMAND_FAN_OFF, COMMAND_FAN_OFF)
