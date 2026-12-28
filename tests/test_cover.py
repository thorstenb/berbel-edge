"""Lift cover entity tests for the Berbel Skyline integration.

These tests need Home Assistant and its custom-component test plugin.
"""

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from berbel_ble import LiftMotion
from berbel_ble.const import COMMAND_LIFT_DOWN, COMMAND_LIFT_UP
from homeassistant.components.cover import ATTR_CURRENT_POSITION
from homeassistant.const import (
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_STOP_COVER,
    STATE_CLOSED,
    STATE_CLOSING,
    STATE_OPEN,
    STATE_OPENING,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant

from custom_components.berbel.const import CONF_LIFT_BOTTOM_RAW, CONF_LIFT_TOP_RAW

from .common import frame, inject, press_writes
from .ha_setup import hood_entity_id, setup_hood

# The calibration of the reference installation, so the expected percentages match the
# lift position tests of the protocol library.
CALIBRATION = {CONF_LIFT_TOP_RAW: 0x4F, CONF_LIFT_BOTTOM_RAW: 0x91}


@pytest.fixture(autouse=True)
def load_custom_integrations(enable_custom_integrations, mock_bluetooth):
    """Let Home Assistant find the integration and set up bluetooth without a radio."""
    yield


async def test_the_lift_position_spans_the_calibrated_range(
    hass: HomeAssistant,
) -> None:
    """The cover is open with a position percentage in between, and closed at the
    bottom end stop."""
    harness = await setup_hood(hass, options=CALIBRATION)
    entity_id = hood_entity_id(hass, "cover", "lift")

    state = hass.states.get(entity_id)
    assert state.state == STATE_OPEN
    assert state.attributes[ATTR_CURRENT_POSITION] == 21

    inject(harness.device, frame(LiftMotion.STOPPED, 0x91))
    state = hass.states.get(entity_id)
    assert state.state == STATE_CLOSED
    assert state.attributes[ATTR_CURRENT_POSITION] == 0

    inject(harness.device, frame(LiftMotion.IDLE_TOP, 0x4F))
    state = hass.states.get(entity_id)
    assert state.state == STATE_OPEN
    assert state.attributes[ATTR_CURRENT_POSITION] == 100


async def test_a_moving_lift_reports_opening_and_closing(hass: HomeAssistant) -> None:
    """An upward run shows as opening and a downward run as closing, through the
    end-approach zone included."""
    harness = await setup_hood(hass, options=CALIBRATION)
    entity_id = hood_entity_id(hass, "cover", "lift")

    inject(harness.device, frame(LiftMotion.MOVING_UP, 0x70))
    assert hass.states.get(entity_id).state == STATE_OPENING
    inject(harness.device, frame(LiftMotion.MOVING_DOWN_END, 0x8C))
    assert hass.states.get(entity_id).state == STATE_CLOSING


async def test_the_lift_is_unknown_before_the_first_frame(hass: HomeAssistant) -> None:
    """Without a state frame the cover has no position and no open or closed state."""
    await setup_hood(hass, state_frame=None, settings_frame=None, options=CALIBRATION)
    state = hass.states.get(hood_entity_id(hass, "cover", "lift"))
    assert state.state == STATE_UNKNOWN
    assert ATTR_CURRENT_POSITION not in state.attributes


async def test_the_cover_services_press_the_lift_buttons(hass: HomeAssistant) -> None:
    """Open and close press the matching direction button, and stop presses the
    direction the lift is travelling in."""
    harness = await setup_hood(hass, options=CALIBRATION)
    entity_id = hood_entity_id(hass, "cover", "lift")

    await hass.services.async_call(
        "cover", SERVICE_OPEN_COVER, {"entity_id": entity_id}, blocking=True
    )
    assert harness.client.writes == press_writes(COMMAND_LIFT_UP)

    harness.client.writes.clear()
    await hass.services.async_call(
        "cover", SERVICE_CLOSE_COVER, {"entity_id": entity_id}, blocking=True
    )
    assert harness.client.writes == press_writes(COMMAND_LIFT_DOWN)

    harness.client.writes.clear()
    inject(harness.device, frame(LiftMotion.MOVING_DOWN, 0x70))
    await hass.services.async_call(
        "cover", SERVICE_STOP_COVER, {"entity_id": entity_id}, blocking=True
    )
    assert harness.client.writes == press_writes(COMMAND_LIFT_DOWN)
