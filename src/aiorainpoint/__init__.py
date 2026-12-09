"""
RainPoint API module.

Re-exports the client, the push client, the per-model decoders, the catalog
lookups and the helpers callers need, so they import all of them from one
place. Model identifiers and the model table live in the ``models`` namespace.
"""

from . import models as models
from ._client import RainPointApiError, RainPointClient, RainPointDecodeError, RainPointError, RainPointThrottledError
from ._decoders import (
    SINGLE_OUTLET_GALLONS_PER_COUNT,
    USAGE_GALLONS_PER_COUNT,
    decode_co2,
    decode_flow_meter,
    decode_flowmeter,  # Alias for backward compatibility
    decode_hcs005frf,
    decode_hcs014arf,
    decode_hcs015arf,
    decode_hcs024frf_v1,
    decode_hcs044frf,
    decode_hcs0528arf,
    decode_hic801w,
    decode_hic1208w,
    decode_htv145frf,
    decode_htv210b,
    decode_htv210b_dp_state,
    decode_htv213frf_valve,
    decode_hws019wrf_v2,
    decode_moisture_full,
    decode_moisture_simple,
    decode_packed_timestamp,
    decode_pool,
    decode_pool_plus,
    decode_rain,
    decode_temphum,
    decode_unknown,
    decode_valve_hub,
)
from ._generic_decoder import decode_generic, is_ascii_declined
from ._mqtt import RainPointMqttClient
from ._product_catalog import (
    UNCODED_VARIANT,
    get_catalog_entry,
    get_catalog_fingerprint,
    get_catalog_port_number,
    get_catalog_variant_codes,
)
from ._trust import has_bluetooth_control_identity, is_hand_written_model
from ._utils import (
    decode_packed_report_time,
    encode_dp_duration_param,
    f10_to_c,
    is_ascii_payload,
    parse_entries,
    parse_hub_broadcast_flag,
    parse_sub_power_mode,
    splice_hub_broadcast_param,
    splice_sub_power_mode,
    split_prefix,
    summarize_record,
    valid_rssi_dbm,
)
from ._validators import (
    BATTERY_FLAG_STATES,
    battery_flag_is_low,
    battery_flag_state,
    battery_flag_to_percent,
)

__all__ = [
    "BATTERY_FLAG_STATES",
    "SINGLE_OUTLET_GALLONS_PER_COUNT",
    "UNCODED_VARIANT",
    "USAGE_GALLONS_PER_COUNT",
    "RainPointApiError",
    "RainPointClient",
    "RainPointDecodeError",
    "RainPointError",
    "RainPointMqttClient",
    "RainPointThrottledError",
    "battery_flag_is_low",
    "battery_flag_state",
    "battery_flag_to_percent",
    "decode_co2",
    "decode_flow_meter",
    "decode_flowmeter",  # Alias for backward compatibility
    "decode_generic",
    "decode_hcs005frf",
    "decode_hcs014arf",
    "decode_hcs015arf",
    "decode_hcs024frf_v1",
    "decode_hcs044frf",
    "decode_hcs0528arf",
    "decode_hic801w",
    "decode_hic1208w",
    "decode_htv145frf",
    "decode_htv210b",
    "decode_htv210b_dp_state",
    "decode_htv213frf_valve",
    "decode_hws019wrf_v2",
    "decode_moisture_full",
    "decode_moisture_simple",
    "decode_packed_report_time",
    "decode_packed_timestamp",
    "decode_pool",
    "decode_pool_plus",
    "decode_rain",
    "decode_temphum",
    "decode_unknown",
    "decode_valve_hub",
    "encode_dp_duration_param",
    "f10_to_c",
    "get_catalog_entry",
    "get_catalog_fingerprint",
    "get_catalog_port_number",
    "get_catalog_variant_codes",
    "has_bluetooth_control_identity",
    "is_ascii_declined",
    "is_ascii_payload",
    "is_hand_written_model",
    "parse_entries",
    "parse_hub_broadcast_flag",
    "parse_sub_power_mode",
    "splice_hub_broadcast_param",
    "splice_sub_power_mode",
    "split_prefix",
    "summarize_record",
    "valid_rssi_dbm",
]
