# Supported models

## Decoding a reading

`get_device_status(mid)` and `get_multiple_device_status(hubs)` return a `subDeviceStatus` list for each hub. Each entry has an `id` such as `D1` and a `value` holding the raw payload string. The model is not in that entry: it is on the matching sub-device record from `get_devices_by_hid`, under the hub's `subDevices`, where `D1` is the record with `addr` 1. Look the model up in `aiorainpoint.models.MODELS` and pass the payload to that row's decoder:

```python
from aiorainpoint import models

by_addr = {sub["addr"]: sub for sub in hub["subDevices"]}
for entry in status["subDeviceStatus"]:
    sub_device = by_addr.get(int(entry["id"].removeprefix("D")))
    spec = models.MODELS.get(sub_device["model"]) if sub_device else None
    if spec is not None:
        reading = spec.decoder(entry["value"])
```

A decoder returns a dict of that device's fields, and raises `RainPointDecodeError` on a payload it cannot read at all, without logging it, so the caller chooses how to report it. A payload it can read in part still returns a dict: the HTV213FRF decoder, for one, logs a warning and leaves out a zone it cannot parse.

## Reading the battery

A decoder for a battery-powered device includes `battery_flag`, the raw battery byte the device reports, or `None` when the payload has none or the model's battery field is not yet confirmed. Three helpers turn it into something to show:

| Flag | `battery_flag_state` | `battery_flag_is_low` | `battery_flag_to_percent` |
| --- | --- | --- | --- |
| 1 | `"ok"` | `False` | `100` |
| 2 | `"low"` | `True` | `None` |
| 3 | `"too_low_to_operate"` | `True` | `None` |
| Any other value, or `None` | `None` | `None` | `None` |

Flag 3 is the reading at which the RainPoint app has shown "Battery too low to operate". No flag has been matched to a measured charge level, so only flag 1 gives a percentage, and a value never seen on a device reads as unknown rather than as healthy. `BATTERY_FLAG_STATES` lists the three state keys in flag order, ready to use as an enum's options.

## Hand-written models

| Model | Device | Family |
| --- | --- | --- |
| HCS005FRF | Soil moisture sensor | sensor |
| HCS008FRF | Flow meter | sensor |
| HCS012ARF | Rain gauge | sensor |
| HCS014ARF | Temperature and humidity sensor | sensor |
| HCS015ARF | Pool temperature sensor | sensor |
| HCS015ARF+ | Pool and ambient temperature and humidity sensor | sensor |
| HCS021FRF | Soil moisture, temperature and light sensor | sensor |
| HCS024FRF-V1 | Multi-sensor | sensor |
| HCS026FRF | Soil moisture sensor | sensor |
| HCS044FRF | Rain detector | sensor |
| HCS0528ARF | Pool temperature sensor | sensor |
| HCS0530THO | CO2, temperature and humidity sensor | sensor |
| HTV113FRF, HTV145FRF, HTV157B, HTP115FRF, HTP160FRF | Single-outlet water timer | single_outlet_timer |
| HTV213FRF, HTV245FRF, HTV345FRF, HTV405FRF, HTV445FRF | Multi-zone valve | zone_valve |
| HTV0540FRF | Irrigation valve hub | valve_hub |
| HTV210B | Bluetooth-capable valve | bt_valve |
| HIC801W | 8-station irrigation controller | station_controller |
| HIC1208W | 8-station irrigation controller (read-only) | station_controller |
| HWS019WRF-V2 | Display hub | display_hub |

Each `ModelSpec` row states its decoder and family. Valves and the HIC801W controller also state the unit their run duration is read in and the endpoint their commands go through. The HIC1208W row states neither: it reads status only, and nothing in this package can send it commands yet. Nothing in a row comes from the cloud's product catalog, so a catalog that fails to load cannot change how a supported device decodes or is driven.

## Controlling a valve

Send commands to the endpoint the row names:

- `ControlEndpoint.WORK_MODE`: call `control_work_mode(...)` with the duration as an int in the row's `duration_unit` (seconds for the RF valves, minutes for the HIC801W).
- `ControlEndpoint.WORK_MODE_DP`: call `control_work_mode_dp(...)` with `param=encode_dp_duration_param(seconds)`.

A device that is already in the state the command asked for answers with code 4, which both methods treat as success.

## Other models

`is_hand_written_model(model)` tells whether a model has a row. For one without, `decode_generic(raw, model, model_code)` makes a best-effort decode from the payload structure and the product catalog. Its output is meant for diagnostics and bug reports, not for driving a device. To request support for a new device, open a new device issue on [ha-rainpoint](https://github.com/funkadelic/ha-rainpoint/issues/new/choose) with its diagnostics file.

The catalog lookups (`get_catalog_entry`, `get_catalog_port_number`, `get_catalog_variant_codes`) read a snapshot of the cloud's product catalog that ships with the package. They never make a network call, and a snapshot that fails to load makes them return nothing rather than raise.
