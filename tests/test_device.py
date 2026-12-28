"""BerbelDevice tests that run without a radio.

The tests inject captured frames through the indication handlers and
check:
 - the state tracking
 - the lift calibration
 - the position percentage
 - the callback plumbing
 - the command button press thingits for the fan and the lift
 - and the read-modify-write frame helpers for the lights and the
   color temperatures.

The Bluetooth client is a small mockup that records writes. The Kelvin
mapping helpers from the integration constants are tested here too,
loaded straight from their source file because they have no Home
Assistant dependencies.

"""

import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest
from berbel_ble import BerbelDevice, LiftMotion
from berbel_ble.const import (
    CHAR_DEVICE_INFO,
    CHAR_FIRMWARE_REVISION,
    CHAR_MAIN_STATE,
    CHAR_MODEL_NUMBER,
    CHAR_SETTINGS,
    COMMAND_FAN_BOOST,
    COMMAND_FAN_LEVEL_1,
    COMMAND_FAN_LEVEL_2,
    COMMAND_FAN_LEVEL_3,
    COMMAND_FAN_OFF,
    COMMAND_LIFT_DOWN,
    COMMAND_LIFT_UP,
    SETTINGS_OFFSET_DOWN_COLOR_TEMP,
    SETTINGS_OFFSET_EFFECT_COLOR_TEMP,
    SETTINGS_OFFSET_TOP_COLOR_TEMP,
    STATE_OFFSET_DOWN_BRIGHTNESS,
    STATE_OFFSET_EFFECT_BLUE,
    STATE_OFFSET_EFFECT_BRIGHTNESS,
    STATE_OFFSET_EFFECT_GREEN,
    STATE_OFFSET_EFFECT_RED,
    STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS,
    STATE_OFFSET_FAN_RUN_ON,
    STATE_OFFSET_TOP_BRIGHTNESS,
)

from .common import (
    ADDRESS,
    SETTINGS_FRAME,
    FakeBLEDevice,
    FakeClient,
    frame,
    frame_with,
    inject,
    inject_settings,
    press_writes,
)

# hack to load Kelvin mapping helpers
_INTEGRATION_CONST_SPEC = importlib.util.spec_from_file_location(
    "berbel_integration_const",
    Path(__file__).resolve().parent.parent / "custom_components" / "berbel" / "const.py",
)
integration_const = importlib.util.module_from_spec(_INTEGRATION_CONST_SPEC)
_INTEGRATION_CONST_SPEC.loader.exec_module(integration_const)

def make_device(**kwargs) -> BerbelDevice:
    return BerbelDevice(FakeBLEDevice(), **kwargs)


def connected_device(echo_frames: bool = False) -> tuple[BerbelDevice, FakeClient]:
    """A device with a fake connected client, so the write helpers can
    run. With echo_frames, every frame write comes straight back as an
    indication carrying the written bytes, which is how the hood
    confirms a frame write.

    """
    device = make_device()
    client = FakeClient()
    device._client = client
    if echo_frames:

        def respond(characteristic: str, data: bytes) -> None:
            if characteristic == CHAR_MAIN_STATE:
                inject(device, data)
            elif characteristic == CHAR_SETTINGS:
                inject_settings(device, data)

        client.respond = respond
    return device, client


async def deliver_state_after_press(
    device: BerbelDevice, client: FakeClient, data: bytes
) -> None:
    """Wait until one press and release pair has been written, then deliver the frame."""
    for _ in range(400):
        if len(client.writes) >= 2:
            break
        await asyncio.sleep(0.005)
    inject(device, data)


def test_state_updates_with_every_indication():
    device = make_device()
    assert device.state is None
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    assert device.state is not None
    assert device.state.lift_position_raw == 0x4F
    inject(device, frame(LiftMotion.STOPPED, 0x83))
    assert device.state.lift_position_raw == 0x83


def test_short_state_frame_is_dropped():
    device = make_device()
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    before = device.state
    inject(device, frame(LiftMotion.STOPPED, 0x83)[:19])
    assert device.state is before


def test_state_callback_fires_until_unsubscribed():
    device = make_device()
    seen = []
    unsubscribe = device.register_callback(seen.append)
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    assert len(seen) == 1
    assert seen[0].lift_motion == LiftMotion.IDLE_TOP
    unsubscribe()
    inject(device, frame(LiftMotion.STOPPED, 0x83))
    assert len(seen) == 1
    unsubscribe()


def test_settings_callback_fires_until_unsubscribed():
    device = make_device()
    seen = []
    unsubscribe = device.register_settings_callback(seen.append)
    inject_settings(device, SETTINGS_FRAME)
    assert len(seen) == 1
    assert seen[0].down_color_temp == 0x1A
    assert device.settings is seen[0]
    unsubscribe()
    inject_settings(device, SETTINGS_FRAME)
    assert len(seen) == 1


def test_default_calibration_matches_the_reference_installation():
    device = make_device()
    assert device.lift_top_raw == 0x0F
    assert device.lift_bottom_raw == 0xE0


def test_idle_at_top_records_the_top_end_stop():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    seen = []
    device.register_calibration_callback(lambda top, bottom: seen.append((top, bottom)))
    inject(device, frame(LiftMotion.IDLE_TOP, 0x52))
    assert device.lift_top_raw == 0x52
    assert device.lift_bottom_raw == 0x91
    assert seen == [(0x52, 0x91)]


def test_idle_at_top_with_the_known_value_fires_no_callback():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    seen = []
    device.register_calibration_callback(lambda top, bottom: seen.append((top, bottom)))
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    assert seen == []


def test_down_run_that_stops_on_its_own_records_the_bottom_end_stop():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    seen = []
    device.register_calibration_callback(lambda top, bottom: seen.append((top, bottom)))
    inject(device, frame(LiftMotion.MOVING_DOWN, 0x80))
    inject(device, frame(LiftMotion.MOVING_DOWN_END, 0x8C))
    inject(device, frame(LiftMotion.STOPPED, 0x8F))
    assert device.lift_bottom_raw == 0x8F
    assert seen == [(0x4F, 0x8F)]
    # Reaching the same end stop again changes nothing, so no further callback fires.
    inject(device, frame(LiftMotion.MOVING_DOWN, 0x80))
    inject(device, frame(LiftMotion.STOPPED, 0x8F))
    assert seen == [(0x4F, 0x8F)]


def test_requested_stop_records_no_bottom_end_stop():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    device._client = FakeClient()
    seen = []
    device.register_calibration_callback(lambda top, bottom: seen.append((top, bottom)))
    inject(device, frame(LiftMotion.MOVING_DOWN, 0x7A))
    asyncio.run(device.lift_stop())
    inject(device, frame(LiftMotion.STOPPED, 0x7C))
    assert device.lift_bottom_raw == 0x91
    assert seen == []


def test_up_run_that_stops_records_no_bottom_end_stop():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    inject(device, frame(LiftMotion.MOVING_UP, 0x7A))
    inject(device, frame(LiftMotion.STOPPED, 0x78))
    assert device.lift_bottom_raw == 0x91


def test_lift_stop_presses_the_direction_of_travel():
    device, client = connected_device()
    inject(device, frame(LiftMotion.MOVING_DOWN, 0x7A))
    asyncio.run(device.lift_stop())
    assert client.writes == press_writes(COMMAND_LIFT_DOWN)


def test_lift_stop_leaves_an_idle_lift_alone():
    device, client = connected_device()
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    asyncio.run(device.lift_stop())
    assert client.writes == []


def test_lift_up_and_lift_down_press_their_direction_commands():
    device, client = connected_device()
    asyncio.run(device.lift_up())
    asyncio.run(device.lift_down())
    assert client.writes == press_writes(COMMAND_LIFT_UP, COMMAND_LIFT_DOWN)


def test_lift_position_is_none_before_the_first_frame():
    device = make_device()
    assert device.lift_position_pct() is None


def test_lift_position_spans_the_calibrated_range():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    assert device.lift_position_pct() == 100
    inject(device, frame(LiftMotion.STOPPED, 0x91))
    assert device.lift_position_pct() == 0
    inject(device, frame(LiftMotion.STOPPED, 0x83))
    # (0x91 - 0x83) * 100 / (0x91 - 0x4f) is roughly 21%.
    assert device.lift_position_pct() == 21


def test_lift_position_is_clamped_outside_the_calibrated_range():
    device = make_device(lift_top_raw=0x4F, lift_bottom_raw=0x91)
    inject(device, frame(LiftMotion.STOPPED, 0x20))
    assert device.lift_position_pct() == 100
    inject(device, frame(LiftMotion.STOPPED, 0xA0))
    assert device.lift_position_pct() == 0


def test_lift_position_is_none_while_the_calibration_span_is_empty():
    device = make_device(lift_top_raw=0x60, lift_bottom_raw=0x60)
    inject(device, frame(LiftMotion.STOPPED, 0x60))
    assert device.lift_position_pct() is None


def test_availability_callback_fires_until_unsubscribed():
    device = make_device()
    seen = []
    unsubscribe = device.register_availability_callback(seen.append)
    assert device.available is False
    device._set_available(True)
    assert seen == [True]
    unsubscribe()
    device._set_available(False)
    assert seen == [True]


def test_set_fan_level_maps_levels_one_to_three_onto_the_fan_commands():
    device, client = connected_device()

    async def run() -> None:
        for level in (1, 2, 3):
            await device.set_fan_level(level)

    asyncio.run(run())
    assert client.writes == press_writes(
        COMMAND_FAN_LEVEL_1, COMMAND_FAN_LEVEL_2, COMMAND_FAN_LEVEL_3
    )


def test_set_fan_level_rejects_levels_the_hood_does_not_have():
    device, client = connected_device()
    for level in (0, 4, -1):
        with pytest.raises(ValueError):
            asyncio.run(device.set_fan_level(level))
    assert client.writes == []


def test_set_fan_boost_presses_the_intensive_level_command():
    device, client = connected_device()
    asyncio.run(device.set_fan_boost())
    assert client.writes == press_writes(COMMAND_FAN_BOOST)


def test_fan_run_on_presses_the_off_button_once():
    device, client = connected_device()
    asyncio.run(device.fan_run_on())
    assert client.writes == press_writes(COMMAND_FAN_OFF)


def test_fan_off_presses_once_when_the_next_frame_shows_the_fan_off():
    device, client = connected_device()

    async def run() -> None:
        task = asyncio.create_task(device.fan_off())
        await deliver_state_after_press(
            device, client, frame(LiftMotion.IDLE_TOP, 0x4F)
        )
        await task

    asyncio.run(run())
    assert client.writes == press_writes(COMMAND_FAN_OFF)


def test_fan_off_presses_again_when_the_next_frame_still_shows_run_on():
    device, client = connected_device()

    async def run() -> None:
        task = asyncio.create_task(device.fan_off())
        await deliver_state_after_press(
            device,
            client,
            frame(LiftMotion.IDLE_TOP, 0x4F, {STATE_OFFSET_FAN_RUN_ON: 0x01}),
        )
        await task

    asyncio.run(run())
    assert client.writes == press_writes(COMMAND_FAN_OFF, COMMAND_FAN_OFF)


def test_fan_off_presses_once_when_no_frame_arrives_within_the_timeout(monkeypatch):
    monkeypatch.setattr("berbel_ble.device.FAN_OFF_STATE_TIMEOUT_SECONDS", 0.05)
    device, client = connected_device()
    asyncio.run(device.fan_off())
    assert client.writes == press_writes(COMMAND_FAN_OFF)


def test_set_down_light_changes_the_brightness_and_round_trips_the_rest():
    device, client = connected_device(echo_frames=True)
    last = frame(LiftMotion.IDLE_TOP, 0x4F)
    inject(device, last)
    asyncio.run(device.set_down_light(0x80))
    assert client.writes == [
        (CHAR_MAIN_STATE, frame_with(last, {STATE_OFFSET_DOWN_BRIGHTNESS: 0x80}))
    ]


def test_set_top_light_changes_the_brightness_and_round_trips_the_rest():
    device, client = connected_device(echo_frames=True)
    last = frame(LiftMotion.IDLE_TOP, 0x4F)
    inject(device, last)
    asyncio.run(device.set_top_light(0x40))
    assert client.writes == [
        (CHAR_MAIN_STATE, frame_with(last, {STATE_OFFSET_TOP_BRIGHTNESS: 0x40}))
    ]


def test_set_effect_color_sets_the_color_bytes_and_switches_white_mode_off():
    device, client = connected_device(echo_frames=True)
    # Start from a frame with the white mode on, so the write for sure switches it off.
    last = frame(
        LiftMotion.IDLE_TOP, 0x4F, {STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS: 0x99}
    )
    inject(device, last)
    asyncio.run(device.set_effect_color((0x11, 0x22, 0x33), 0x44))
    assert client.writes == [
        (
            CHAR_MAIN_STATE,
            frame_with(
                last,
                {
                    STATE_OFFSET_EFFECT_RED: 0x11,
                    STATE_OFFSET_EFFECT_GREEN: 0x22,
                    STATE_OFFSET_EFFECT_BLUE: 0x33,
                    STATE_OFFSET_EFFECT_BRIGHTNESS: 0x44,
                    STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS: 0x00,
                },
            ),
        )
    ]


def test_set_effect_white_sets_the_brightness_and_switches_color_mode_off():
    device, client = connected_device(echo_frames=True)
    # The template frame has the color mode on, so the write for sure switches it off.
    last = frame(LiftMotion.IDLE_TOP, 0x4F)
    inject(device, last)
    asyncio.run(device.set_effect_white(0x55))
    assert client.writes == [
        (
            CHAR_MAIN_STATE,
            frame_with(
                last,
                {
                    STATE_OFFSET_EFFECT_WHITE_BRIGHTNESS: 0x55,
                    STATE_OFFSET_EFFECT_BRIGHTNESS: 0x00,
                },
            ),
        )
    ]


def test_each_color_temp_setter_changes_only_its_own_settings_byte():
    device, client = connected_device(echo_frames=True)
    inject_settings(device, SETTINGS_FRAME)
    asyncio.run(device.set_down_color_temp(0x20))
    asyncio.run(device.set_effect_color_temp(0x40))
    asyncio.run(device.set_top_color_temp(0x60))
    # Each write starts from the frame the previous write has
    # imprinted on the hood. Modified bytes accumulate, and everything
    # else round-trips unchanged.
    first = frame_with(SETTINGS_FRAME, {SETTINGS_OFFSET_DOWN_COLOR_TEMP: 0x20})
    second = frame_with(first, {SETTINGS_OFFSET_EFFECT_COLOR_TEMP: 0x40})
    third = frame_with(second, {SETTINGS_OFFSET_TOP_COLOR_TEMP: 0x60})
    assert client.writes == [
        (CHAR_SETTINGS, first),
        (CHAR_SETTINGS, second),
        (CHAR_SETTINGS, third),
    ]


def test_kelvin_byte_mapping_spans_the_full_scale_with_warmer_as_higher():
    assert integration_const.kelvin_to_byte(integration_const.MAX_KELVIN) == 0
    assert integration_const.kelvin_to_byte(integration_const.MIN_KELVIN) == 255
    assert integration_const.byte_to_kelvin(0) == integration_const.MAX_KELVIN
    assert integration_const.byte_to_kelvin(255) == integration_const.MIN_KELVIN
    # A warmer (lower Kelvin) light leads to higher byte value.
    assert integration_const.kelvin_to_byte(3000) > integration_const.kelvin_to_byte(6000)


def test_kelvin_values_outside_the_supported_range_are_clamped():
    assert integration_const.kelvin_to_byte(10000) == 0
    assert integration_const.kelvin_to_byte(1000) == 255


def test_color_temp_bytes_round_trip_through_kelvin_unchanged():
    for byte in (0, 1, 64, 128, 191, 254, 255):
        kelvin = integration_const.byte_to_kelvin(byte)
        assert integration_const.kelvin_to_byte(kelvin) == byte


# Tests of the connection lifecycle: start, stop, disconnects and the
# reconnect loop, with establish_connection patched to hand out fake
# clients.


DEVICE_NAME_READ = b"SKYLINE_EDGE\x00\xff\xff"


class FakeGattClient:
    """A client as establish_connection returns it: readable characteristics,
    notification bookkeeping and a disconnect."""

    def __init__(self) -> None:
        self.is_connected = True
        self.reads = {
            CHAR_DEVICE_INFO: DEVICE_NAME_READ,
            CHAR_MODEL_NUMBER: b"SKE-100",
            CHAR_FIRMWARE_REVISION: b"1.2.3",
            CHAR_MAIN_STATE: frame(LiftMotion.IDLE_TOP, 0x4F),
            CHAR_SETTINGS: SETTINGS_FRAME,
        }
        self.failing_reads: set[str] = set()
        self.start_notify_error: Exception | None = None
        self.notifying: list[str] = []
        self.stopped_notifications: list[str] = []
        self.disconnected = False
        self.disconnected_callback = None

    async def read_gatt_char(self, characteristic):
        if characteristic in self.failing_reads:
            raise OSError("read failed")
        return bytearray(self.reads[characteristic])

    async def start_notify(self, characteristic, callback):
        if self.start_notify_error is not None:
            raise self.start_notify_error
        self.notifying.append(characteristic)

    async def stop_notify(self, characteristic):
        self.stopped_notifications.append(characteristic)

    async def disconnect(self):
        self.is_connected = False
        self.disconnected = True


def patched_establish(clients: list):
    """Patch establish_connection to hand out the given fake clients in order.
    A list entry that is an exception is raised in place of a connection."""

    async def fake_establish(cls, ble_device, name, disconnected_callback=None, **kwargs):
        item = clients.pop(0)
        if isinstance(item, Exception):
            raise item
        item.disconnected_callback = disconnected_callback
        return item

    return patch("berbel_ble.device.establish_connection", fake_establish)


def test_identity_is_unknown_before_the_first_connection():
    device = make_device()
    assert device.address == ADDRESS
    assert device.name is None
    assert device.model is None
    assert device.fw_version is None


def test_set_ble_device_replaces_the_device_for_the_next_connection():
    device = make_device()
    fresh = FakeBLEDevice()
    device.set_ble_device(fresh)
    assert device._ble_device is fresh


def test_start_reads_the_identity_and_both_frames_and_stop_disconnects():
    device = make_device()
    client = FakeGattClient()

    async def scenario() -> None:
        with patched_establish([client]):
            await device.start()
        assert device.available
        assert device.name == "SKYLINE_EDGE"
        assert device.model == "SKE-100"
        assert device.fw_version == "1.2.3"
        assert device.state is not None
        assert device.settings is not None
        assert client.notifying == [CHAR_MAIN_STATE, CHAR_SETTINGS]
        await device.stop()
        assert client.stopped_notifications == [CHAR_MAIN_STATE, CHAR_SETTINGS]
        assert client.disconnected
        assert not device.available

    asyncio.run(scenario())


def test_start_survives_unreadable_or_empty_identity_strings():
    device = make_device()
    client = FakeGattClient()
    client.failing_reads.add(CHAR_DEVICE_INFO)
    client.reads[CHAR_MODEL_NUMBER] = b"  \x00"

    async def scenario() -> None:
        with patched_establish([client]):
            await device.start()
        assert device.name is None
        assert device.model is None
        assert device.fw_version == "1.2.3"
        await device.stop()

    asyncio.run(scenario())


def test_connecting_while_connected_changes_nothing():
    device = make_device()
    client = FakeGattClient()

    async def scenario() -> None:
        # The empty client list would raise if a second connection were established.
        with patched_establish([client]):
            await device.start()
            await device._connect()
        assert device._client is client
        await device.stop()

    asyncio.run(scenario())


def test_failed_subscription_closes_the_half_established_connection():
    device = make_device()
    client = FakeGattClient()
    client.start_notify_error = OSError("subscription refused")

    async def scenario() -> None:
        with patched_establish([client]), pytest.raises(OSError):
            await device.start()
        assert client.disconnected
        assert not device.available
        await device.stop()

    asyncio.run(scenario())


def test_dropped_connection_reconnects_with_backoff(monkeypatch):
    monkeypatch.setattr("berbel_ble.device.RECONNECT_BACKOFF_BASE_SECONDS", 0.01)
    device = make_device()
    first = FakeGattClient()
    second = FakeGattClient()

    async def scenario() -> None:
        with patched_establish([first, OSError("still away"), second]):
            await device.start()
            first.is_connected = False
            device._handle_disconnect(first)
            assert not device.available
            # A second drop report while the reconnect loop runs starts no second loop.
            await asyncio.sleep(0)
            task = device._reconnect_task
            assert task is not None
            device._schedule_reconnect()
            assert device._reconnect_task is task
            for _ in range(400):
                if device.available:
                    break
                await asyncio.sleep(0.005)
        assert device.available
        assert device._client is second
        await device.stop()

    asyncio.run(scenario())


def test_dropped_foreign_connection_is_ignored():
    device = make_device()
    client = FakeGattClient()

    async def scenario() -> None:
        with patched_establish([client]):
            await device.start()
        stray = FakeGattClient()
        device._handle_disconnect(stray)
        assert device.available
        assert device._client is client
        await device.stop()

    asyncio.run(scenario())


def test_stop_cancels_a_running_reconnect(monkeypatch):
    monkeypatch.setattr("berbel_ble.device.RECONNECT_BACKOFF_BASE_SECONDS", 30.0)
    device = make_device()
    client = FakeGattClient()

    async def failing_establish(*args, **kwargs):
        raise OSError("hood is away")

    async def scenario() -> None:
        with patched_establish([client]):
            await device.start()
        with patch("berbel_ble.device.establish_connection", failing_establish):
            client.is_connected = False
            device._handle_disconnect(client)
            # Let the loop make its failed attempt and settle into the backoff sleep.
            await asyncio.sleep(0.05)
            assert device._reconnect_task is not None
            await device.stop()
        assert device._reconnect_task is None
        assert not device.available

    asyncio.run(scenario())


def test_no_reconnect_is_scheduled_before_start():
    device = make_device()
    device._schedule_reconnect()
    assert device._reconnect_task is None


def test_short_settings_frame_is_dropped():
    device = make_device()
    inject_settings(device, SETTINGS_FRAME)
    before = device.settings
    inject_settings(device, SETTINGS_FRAME[:5])
    assert device.settings is before


def test_commands_require_a_connection():
    device = make_device()
    with pytest.raises(RuntimeError):
        asyncio.run(device.lift_up())


def test_frame_writes_require_a_received_frame():
    device, client = connected_device()
    with pytest.raises(RuntimeError):
        asyncio.run(device.set_down_light(1))
    with pytest.raises(RuntimeError):
        asyncio.run(device.set_down_color_temp(1))
    assert client.writes == []


def test_unconfirmed_frame_writes_return_after_the_timeout(monkeypatch):
    monkeypatch.setattr("berbel_ble.device._FRAME_CONFIRM_TIMEOUT_SECONDS", 0.01)
    device, client = connected_device()
    inject(device, frame(LiftMotion.IDLE_TOP, 0x4F))
    inject_settings(device, SETTINGS_FRAME)
    asyncio.run(device.set_down_light(5))
    asyncio.run(device.set_top_color_temp(5))
    assert len(client.writes) == 2


def test_lift_stop_without_a_state_frame_does_nothing():
    device, client = connected_device()
    asyncio.run(device.lift_stop())
    assert client.writes == []


def test_lift_stop_presses_up_while_the_lift_moves_up():
    device, client = connected_device()
    inject(device, frame(LiftMotion.MOVING_UP, 0x60))
    asyncio.run(device.lift_stop())
    assert client.writes == press_writes(COMMAND_LIFT_UP)


def test_failed_stop_press_withdraws_the_stop_request():
    device, client = connected_device()
    inject(device, frame(LiftMotion.MOVING_DOWN, 0x60))

    def explode(characteristic: str, data: bytes) -> None:
        raise OSError("connection lost")

    client.respond = explode
    with pytest.raises(OSError):
        asyncio.run(device.lift_stop())
    # The stop never reached the hood, so the next stop the lift makes on its own still
    # counts as an end stop.
    assert device._lift_stop_requested is False


def test_unknown_package_attribute_raises():
    import berbel_ble

    with pytest.raises(AttributeError):
        berbel_ble.no_such_export  # noqa: B018
