from math import isfinite

from .DTO.CommonInfoDTO import CommonInfoDTO
from .DTO.RealtimeInfoDTO import RealtimeInfoDTO
from .limits import ApiError

ALIASES = {
    "indoor_temp": "indoor_temperature",
    "configured_indoor_temp": "configured_indoor_temperature",
    "outdoor_temp": "outdoor_temperature",
    "dhw_tank_temp": "ww_temperature",
    "dhw_tset": "ww_temperature_configured",
    "source_inlet_temp": "brine_in_temperature",
    "source_outlet_temp": "brine_out_temperature",
    "source_pressure": "brine_pressure",
    "production_inlet_temp": "heating_in_temperature",
    "production_outlet_temp": "heating_out_temperature",
    "production_pressure": "cv_pressure",
    "compressor_suction_temp": "suction_gas_temperature",
    "compressor_suction_pressure": "suction_gas_pressure",
    "compressor_discharge_temp": "press_gas_temperature",
    "compressor_discharge_pressure": "press_gas_pressure",
    "condensing_temp": "condensation_temperature",
    "evaporation_temp": "evaporation_temperature",
    "inverter_temp": "inverter_temperature",
    "dhw_program_active": "warmwater",
    "heat_program_active": "current_heating_state",
}

GROUPS = ("dg1", "sg2", "sg3", "sg4")
DEMAND = tuple(
    f"{group}_{suffix}" for group in GROUPS for suffix in ("status", "heat_demand", "cool_demand")
)
PROGRAM_FLAGS = tuple(
    f"{name}_program_active" for name in ("active_cooling", "passive_cooling", "pool", "defrost")
)


# The flat controller does not specify meter scales or expose legacy group outputs.
# Accept only known cross-generation aliases and documented flat readings.
FLAT_FIELDS = set(ALIASES) | {
    "overheating",
    "number_of_starts",
    "operation_mode",
    "heating_mode",
    "heat_buffer_tank_temp",
    "cool_buffer_tank_temp",
    "source_deltaT",
    "production_deltaT",
    "annual_total_spf",
    "compressor_runtime",
    "platform",
    "active_program",
    *DEMAND,
    *PROGRAM_FLAGS,
}


def number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if isfinite(result) else None


def boolean(value: object) -> bool | None:
    if isinstance(value, str):
        value = value.strip().lower()
    if value in (1, "1", "on", "true"):
        return True
    if value in (0, "0", "off", "false"):
        return False
    return None


def realtime(payload: object) -> RealtimeInfoDTO:
    if not isinstance(payload, dict):
        raise ApiError("Expected realtime data object")
    flat = "common" not in payload
    raw = payload if flat else payload["common"]
    if not isinstance(raw, dict):
        raise ApiError("Invalid common data")
    fields = FLAT_FIELDS if flat else CommonInfoDTO.__annotations__
    if not raw.keys() & fields:
        raise ApiError("Unrecognized realtime data")
    values = {}
    for key, value in raw.items():
        attr = ALIASES.get(key, key) if flat else key
        if key not in fields:
            continue
        if attr in ("active_program", "active_requests_ww", "alarm_time", "platform"):
            values[attr] = str(value) if isinstance(value, (str, int)) else None
        elif attr in (
            *GROUPS,
            *DEMAND,
            *PROGRAM_FLAGS,
            "alarm_active",
            "warmwater",
            "current_heating_state",
        ):
            values[attr] = boolean(value)
        else:
            values[attr] = number(value)
    return RealtimeInfoDTO(CommonInfoDTO(**values), payload.get("heatpump", []), flat)
