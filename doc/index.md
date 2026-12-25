# Berbel Skyline for Home Assistant

A Home Assistant integration for Berbel Skyline extractor hoods, developed against a Skyline
Edge island hood. It may or may not work with other Berbel models.

The integration talks to the hood directly over Bluetooth Low Energy, so it needs no cloud
account and no extra bridge hardware. Status updates arrive as BLE broadcasts, so changes made
with the device remote show up in Home Assistant near-live.

## Features

- **Lights**: separate level and color temperature controls for the up-light and the hob light,
  plus a continuous RGB control for the effect light.
- **Extractor fan**: three speed levels, with run-on mode and turbo boost selectable separately.
- **Lift**: the hood lift is exposed as a Home Assistant cover entity.

## Installation

Copy the `custom_components/berbel` directory into the `custom_components` directory of your
Home Assistant configuration and restart Home Assistant. The hood is then discovered over
Bluetooth, or can be added manually from the integrations page.

See the [README](https://github.com/thorstenb/berbel-edge#readme) for the full feature list and
current limitations.

## Protocol documentation

The [BLE protocol](berbel-info.md) page documents the reverse-engineered Bluetooth protocol of
the hood: the custom service, its characteristics, and the status and command formats.
