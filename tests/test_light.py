"""Light entity tests for the Berbel Skyline integration.

These tests need Home Assistant and its custom-component test plugin.
"""

import asyncio

import pytest

pytest.importorskip("homeassistant")
pytest.importorskip("pytest_homeassistant_custom_component")

from berbel_ble import LiftMotion
from berbel_ble.const import (
    CHAR_MAIN_STATE,
    CHAR_SETTINGS,
    SETTINGS_OFFSET_DOWN_COLOR_TEMP,
    SETTINGS_OFFSET_TOP_COLOR_TEMP,
    STATE_OFFSET_DOWN_BRIGHTNESS,
    STATE_OFFSET_EFFECT_BRIGHTNESS,
    STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS,
    STATE_OFFSET_TOP_BRIGHTNESS,
)
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_MODE,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_RGB_COLOR,
    ColorMode,
)
from homeassistant.const import (
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant

from custom_components.berbel.berbel_ble import BerbelDevice
from custom_components.berbel.const import byte_to_kelvin, kelvin_to_byte
from custom_components.berbel.light import BerbelEffectLight, BerbelWhiteLight

from .common import SETTINGS_FRAME, FakeBLEDevice, frame, frame_with, inject
from .ha_setup import hood_entity_id, setup_hood


@pytest.fixture(autouse=True)
def load_custom_integrations(enable_custom_integrations, mock_bluetooth):
    """Let Home Assistant find the integration and set up bluetooth without a radio."""
    yield


# The capture template has the down light on at 0xa8, the top light off, and the effect
# light in color mode: RGB (0x5c, 0xff, 0x60) at brightness 0xff.
def light_state(hass: HomeAssistant, suffix: str):
    return hass.states.get(hood_entity_id(hass, "light", suffix))


async def test_the_white_lights_report_brightness_and_color_temperature(
    hass: HomeAssistant,
) -> None:
    """Each white light reports its state frame brightness and its settings frame
    color temperature, mapped onto Kelvin."""
    await setup_hood(hass)

    down = light_state(hass, "down_light")
    assert down.state == STATE_ON
    assert down.attributes[ATTR_BRIGHTNESS] == 0xA8
    assert down.attributes[ATTR_COLOR_TEMP_KELVIN] == byte_to_kelvin(0x1A)

    top = light_state(hass, "top_light")
    assert top.state == STATE_OFF


async def test_the_effect_light_reports_the_active_mode(hass: HomeAssistant) -> None:
    """The mode whose brightness byte is nonzero is the one the light reports."""
    harness = await setup_hood(hass)

    effect = light_state(hass, "effect_light")
    assert effect.state == STATE_ON
    assert effect.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
    assert effect.attributes[ATTR_RGB_COLOR] == (0x5C, 0xFF, 0x60)
    assert effect.attributes[ATTR_BRIGHTNESS] == 0xFF

    inject(
        harness.device,
        frame(
            LiftMotion.STOPPED,
            0x83,
            {
                STATE_OFFSET_EFFECT_BRIGHTNESS: 0,
                STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS: 0x55,
            },
        ),
    )
    effect = light_state(hass, "effect_light")
    assert effect.state == STATE_ON
    assert effect.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
    assert effect.attributes[ATTR_BRIGHTNESS] == 0x55
    assert effect.attributes[ATTR_COLOR_TEMP_KELVIN] == byte_to_kelvin(0xFF)

    inject(
        harness.device,
        frame(
            LiftMotion.STOPPED,
            0x83,
            {
                STATE_OFFSET_EFFECT_BRIGHTNESS: 0,
                STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS: 0,
            },
        ),
    )
    assert light_state(hass, "effect_light").state == STATE_OFF


async def test_the_lights_are_unknown_before_the_first_frame(
    hass: HomeAssistant,
) -> None:
    await setup_hood(hass, state_frame=None, settings_frame=None)
    for suffix in ("down_light", "top_light", "effect_light"):
        assert light_state(hass, suffix).state == STATE_UNKNOWN


async def test_the_color_temperature_is_unknown_without_a_settings_frame(
    hass: HomeAssistant,
) -> None:
    await setup_hood(hass, settings_frame=None)
    down = light_state(hass, "down_light")
    assert down.state == STATE_ON
    assert down.attributes[ATTR_COLOR_TEMP_KELVIN] is None


async def test_turning_a_white_light_on_writes_its_frame_bytes(
    hass: HomeAssistant,
) -> None:
    """A requested brightness goes into the main frame, a requested color
    temperature into the settings frame, and the other bytes round-trip."""
    harness = await setup_hood(hass)
    entity_id = hood_entity_id(hass, "light", "down_light")
    initial = frame(LiftMotion.STOPPED, 0x83)

    await hass.services.async_call(
        "light",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_BRIGHTNESS: 0x40},
        blocking=True,
    )
    dimmed = frame_with(initial, {STATE_OFFSET_DOWN_BRIGHTNESS: 0x40})
    assert harness.client.writes == [(CHAR_MAIN_STATE, dimmed)]

    harness.client.writes.clear()
    await hass.services.async_call(
        "light",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_COLOR_TEMP_KELVIN: 4000},
        blocking=True,
    )
    # Without a requested brightness the light keeps the brightness it has.
    warmed = frame_with(
        SETTINGS_FRAME, {SETTINGS_OFFSET_DOWN_COLOR_TEMP: kelvin_to_byte(4000)}
    )
    assert harness.client.writes == [
        (CHAR_SETTINGS, warmed),
        (CHAR_MAIN_STATE, dimmed),
    ]

    harness.client.writes.clear()
    await hass.services.async_call(
        "light", SERVICE_TURN_OFF, {"entity_id": entity_id}, blocking=True
    )
    assert harness.client.writes == [
        (CHAR_MAIN_STATE, frame_with(dimmed, {STATE_OFFSET_DOWN_BRIGHTNESS: 0}))
    ]


async def test_turning_an_off_light_on_without_a_brightness_goes_to_full(
    hass: HomeAssistant,
) -> None:
    harness = await setup_hood(hass)
    entity_id = hood_entity_id(hass, "light", "top_light")

    await hass.services.async_call(
        "light", SERVICE_TURN_ON, {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).attributes[ATTR_BRIGHTNESS] == 255
    lit = frame_with(
        frame(LiftMotion.STOPPED, 0x83), {STATE_OFFSET_TOP_BRIGHTNESS: 255}
    )
    assert harness.client.writes == [(CHAR_MAIN_STATE, lit)]

    harness.client.writes.clear()
    await hass.services.async_call(
        "light",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_COLOR_TEMP_KELVIN: 5000},
        blocking=True,
    )
    warmed = frame_with(
        SETTINGS_FRAME, {SETTINGS_OFFSET_TOP_COLOR_TEMP: kelvin_to_byte(5000)}
    )
    assert harness.client.writes == [(CHAR_SETTINGS, warmed), (CHAR_MAIN_STATE, lit)]


async def test_the_effect_light_turn_on_picks_the_right_mode(
    hass: HomeAssistant,
) -> None:
    """A requested RGB color selects color mode, a requested color temperature
    selects white mode, and turning on without either keeps the active mode."""
    await setup_hood(hass)
    entity_id = hood_entity_id(hass, "light", "effect_light")

    await hass.services.async_call(
        "light",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_RGB_COLOR: (1, 2, 3), ATTR_BRIGHTNESS: 0x80},
        blocking=True,
    )
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_RGB_COLOR] == (1, 2, 3)
    assert state.attributes[ATTR_BRIGHTNESS] == 0x80

    # Turning on with no arguments keeps the active color mode and its values.
    await hass.services.async_call(
        "light", SERVICE_TURN_ON, {"entity_id": entity_id}, blocking=True
    )
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_COLOR_MODE] == ColorMode.RGB
    assert state.attributes[ATTR_RGB_COLOR] == (1, 2, 3)
    assert state.attributes[ATTR_BRIGHTNESS] == 0x80

    # A color temperature moves the light into white mode at the same brightness.
    await hass.services.async_call(
        "light",
        SERVICE_TURN_ON,
        {"entity_id": entity_id, ATTR_COLOR_TEMP_KELVIN: 3000},
        blocking=True,
    )
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
    assert state.attributes[ATTR_COLOR_TEMP_KELVIN] == byte_to_kelvin(
        kelvin_to_byte(3000)
    )
    assert state.attributes[ATTR_BRIGHTNESS] == 0x80

    await hass.services.async_call(
        "light", SERVICE_TURN_OFF, {"entity_id": entity_id}, blocking=True
    )
    assert hass.states.get(entity_id).state == STATE_OFF

    # From off, turning on without arguments gives white mode at full brightness.
    await hass.services.async_call(
        "light", SERVICE_TURN_ON, {"entity_id": entity_id}, blocking=True
    )
    state = hass.states.get(entity_id)
    assert state.attributes[ATTR_COLOR_MODE] == ColorMode.COLOR_TEMP
    assert state.attributes[ATTR_BRIGHTNESS] == 255


def test_the_effect_light_reports_nothing_before_the_first_frames() -> None:
    """Before any frame arrived the effect light has no mode, no brightness and no
    color temperature. Checked on the entity itself: with an unknown state, the
    state machine never asks for these attributes."""
    light = BerbelEffectLight(BerbelDevice(FakeBLEDevice()))
    assert light.color_mode is None
    assert light.brightness is None
    assert light.color_temp_kelvin is None


def test_the_white_light_channel_accessors_must_be_bound() -> None:
    """BerbelWhiteLight is a skeleton: each channel accessor has to come from a
    subclass."""

    class Unbound(BerbelWhiteLight):
        pass

    light = Unbound.__new__(Unbound)
    with pytest.raises(NotImplementedError):
        light._read_brightness()
    with pytest.raises(NotImplementedError):
        light._read_color_temp_byte()
    with pytest.raises(NotImplementedError):
        asyncio.run(light._write_brightness(1))
    with pytest.raises(NotImplementedError):
        asyncio.run(light._write_color_temp_byte(1))
