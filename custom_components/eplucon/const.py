from __future__ import annotations
from dataclasses import dataclass
from collections.abc import Callable


from homeassistant.components.binary_sensor import (
    BinarySensorEntityDescription,
    BinarySensorDeviceClass,
)

from homeassistant.components.sensor import (
    SensorEntityDescription,
    SensorDeviceClass,
    SensorStateClass,
)

from homeassistant.const import (
    UnitOfTemperature,
    UnitOfPressure,
    UnitOfEnergy,
    UnitOfTime,
    UnitOfPower,
    REVOLUTIONS_PER_MINUTE,
    PERCENTAGE,
    EntityCategory,
)

from typing import Any
from .eplucon_api.readings import number, boolean, DEMAND, PROGRAM_FLAGS


DOMAIN = "eplucon"
MANUFACTURER = "Eplucon"
PLATFORMS = ["sensor", "binary_sensor", "number", "switch", "select", "climate"]
EPLUCON_PORTAL_URL = "https://portaal.eplucon.nl/"
# Passed to the config flow as a description placeholder; hassfest rejects a
# URL written inline in strings.json.
EPLUCON_API_TOKENS_URL = "https://portaal.eplucon.nl/account/api_tokens"

# Config entry keys. The developer options live in their own collapsed
# section of the config flow; `CONF_DEVELOPER_OPTIONS` is the section key the
# frontend nests them under, and they are flattened into the entry data.
CONF_API_TOKEN = "api_token"
CONF_API_ENDPOINT = "api_endpoint"
CONF_DEVELOPER_OPTIONS = "developer_options"
CONF_USE_MOCK_DATA = "use_mock_data"

# Optional web control: the portal website's login, kept in its own collapsed
# section. The 2FA field holds an authenticator key when one was given; a
# one-time code is used for the first login and never stored.
CONF_WEB_CONTROL = "web_control"
CONF_WEB_USERNAME = "web_username"
CONF_WEB_PASSWORD = "web_password"
CONF_WEB_TWO_FACTOR = "web_two_factor"

# The web settings change rarely and each read costs one portal request per
# setting per heat pump. Polling also keeps a 2FA-verified session alive: the
# portal drops it after 2 hours without a request.
WEB_CONTROL_SCAN_INTERVAL = 300

# Seconds between refreshes. Every refresh costs two portal requests per heat
# pump and one per zone controller, so the floor stops it hammering the portal.
DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 30
MAX_SCAN_INTERVAL = 3600

# Module types this integration knows how to handle.
HEAT_PUMP_TYPES = ["heat_pump"]
ZONE_CONTROLLER_TYPES = ["zones_system_controller", "zones_controller"]
SUPPORTED_TYPES = HEAT_PUMP_TYPES + ZONE_CONTROLLER_TYPES



# -------------------------
# Helper functions
# -------------------------

def get_friendly_operation_mode_text(device) -> str | None:
    try:
        operation_mode = int(device.realtime_info.common.operation_mode)
        if device.realtime_info.flat:
            return {0: "Verwarming", 1: "Koeling", 2: "Auto", 3: "Verwarming en koeling", 4: "Auto th-TOUCH", 5: "Haard"}.get(operation_mode)
    except (TypeError, ValueError):
        return None

    return {
        1: "Koeling",
        2: "Verwarming",
        3: "Auto th-TOUCH",
        4: "Auto Wp",
        5: "Haard",
    }.get(operation_mode, "Unknown operation mode")

def get_friendly_heating_mode_text(device) -> str | None:
    try:
        heating_mode = int(device.realtime_info.common.heating_mode)
    except (TypeError, ValueError):
        return None

    return {
        0: "Off",
        1: "On",
        2: "Emergency operation",
        3: "APX",
    }.get(heating_mode, "Unknown operation mode")

# ------------------------------------------------------------------------------------

@dataclass(kw_only=True)
class EpluconSensorEntityDescription(SensorEntityDescription):
    key: str
    name: str
    value_fn: Callable[[Any], Any]
    exists_fn: Callable[[Any], bool] = lambda _: True


@dataclass(kw_only=True)
class EpluconBinarySensorEntityDescription(BinarySensorEntityDescription):
    key: str
    name: str
    value_fn: Callable[[Any], bool | None] | None = None
    exists_fn: Callable[[Any], bool] = lambda _: True




RAW_SENSOR_DEFS = [
    # Numeric sensors
    {"key": "indoor_temperature", "name": "Indoor Temperature", "attr": "indoor_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "outdoor_temperature", "name": "Outdoor Temperature", "attr": "outdoor_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "brine_in_temperature", "name": "Brine In Temperature", "attr": "brine_in_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "brine_out_temperature", "name": "Brine Out Temperature", "attr": "brine_out_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "configured_indoor_temperature", "name": "Configured Indoor Temperature", "attr": "configured_indoor_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "heating_in_temperature", "name": "Heating In Temperature", "attr": "heating_in_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "heating_out_temperature", "name": "Heating Out Temperature", "attr": "heating_out_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "ww_temperature", "name": "WW Temperature", "attr": "ww_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "ww_temperature_configured", "name": "WW Temperature Configured", "attr": "ww_temperature_configured", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "brine_pressure", "name": "Brine Pressure", "attr": "brine_pressure", "unit": UnitOfPressure.BAR, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.PRESSURE},
    {"key": "cv_pressure", "name": "CV Pressure", "attr": "cv_pressure", "unit": UnitOfPressure.BAR, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.PRESSURE},
    {"key": "suction_gas_pressure", "name": "Suction Gas Pressure", "attr": "suction_gas_pressure", "unit": UnitOfPressure.BAR, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.PRESSURE},
    {"key": "press_gas_pressure", "name": "Press Gas Pressure", "attr": "press_gas_pressure", "unit": UnitOfPressure.BAR, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.PRESSURE},
    {"key": "suction_gas_temperature", "name": "Suction Gas Temperature", "attr": "suction_gas_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "press_gas_temperature", "name": "Press Gas Temperature", "attr": "press_gas_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "condensation_temperature", "name": "Condensation Temperature", "attr": "condensation_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "evaporation_temperature", "name": "Evaporation Temperature", "attr": "evaporation_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "inverter_temperature", "name": "Inverter Temperature", "attr": "inverter_temperature", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE},
    {"key": "compressor_speed", "name": "Compressor Speed", "attr": "compressor_speed", "unit": REVOLUTIONS_PER_MINUTE, "state_class": SensorStateClass.MEASUREMENT},
    {"key": "brine_circulation_pump", "name": "Brine Circulation Pump", "attr": "brine_circulation_pump", "unit": PERCENTAGE, "state_class": SensorStateClass.MEASUREMENT},
    {"key": "production_circulation_pump", "name": "Production Circulation Pump", "attr": "production_circulation_pump", "unit": PERCENTAGE, "state_class": SensorStateClass.MEASUREMENT},
    {"key": "act_vent_rpm", "name": "Act Vent RPM", "attr": "act_vent_rpm", "unit": REVOLUTIONS_PER_MINUTE, "state_class": SensorStateClass.MEASUREMENT},
    {"key": "total_active_power", "name": "Total Active Power", "attr": "total_active_power", "unit": UnitOfPower.KILO_WATT, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.POWER},
    {"key": "energy_usage", "name": "Energy Usage", "attr": "energy_usage", "unit": UnitOfEnergy.KILO_WATT_HOUR, "state_class": SensorStateClass.TOTAL_INCREASING, "device_class": SensorDeviceClass.ENERGY},
    {"key": "energy_delivered", "name": "Energy Delivered", "attr": "energy_delivered", "unit": UnitOfEnergy.KILO_WATT_HOUR, "state_class": SensorStateClass.TOTAL_INCREASING, "device_class": SensorDeviceClass.ENERGY},
    {"key": "import_energy", "name": "Import Energy", "attr": "import_energy", "unit": UnitOfEnergy.KILO_WATT_HOUR, "state_class": SensorStateClass.TOTAL_INCREASING, "device_class": SensorDeviceClass.ENERGY},
    {"key": "export_energy", "name": "Export Energy", "attr": "export_energy", "unit": UnitOfEnergy.KILO_WATT_HOUR, "state_class": SensorStateClass.TOTAL_INCREASING, "device_class": SensorDeviceClass.ENERGY},
    {"key": "spf", "name": "Seasonal Performance Factor (SPF)", "attr": "spf", "state_class": SensorStateClass.MEASUREMENT},
    {"key": "overheating", "name": "Overheating", "attr": "overheating", "unit": UnitOfTemperature.CELSIUS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.TEMPERATURE_DELTA},
    {"key": "position_expansion_ventil", "name": "Position Expansion Ventil", "attr": "position_expansion_ventil", "unit": PERCENTAGE, "state_class": SensorStateClass.MEASUREMENT},
    {"key": "number_of_starts", "name": "Number of Starts", "attr": "number_of_starts", "state_class": SensorStateClass.TOTAL_INCREASING},
    {"key": "operating_hours", "name": "Operating Hours", "attr": "operating_hours", "unit": UnitOfTime.HOURS, "state_class": SensorStateClass.MEASUREMENT, "device_class": SensorDeviceClass.DURATION},
]

# ON/OFF sensors
ONOFF_SENSOR_DEFS = [
    {"key": "dg1", "name": "Direct Outlet (DG1)", "attr": "dg1", "device_class": BinarySensorDeviceClass.RUNNING},
    {"key": "sg2", "name": "Mixture Outlet (SG2)", "attr": "sg2", "device_class": BinarySensorDeviceClass.RUNNING},
    {"key": "sg3", "name": "Mixture Outlet (SG3)", "attr": "sg3", "device_class": BinarySensorDeviceClass.RUNNING},
    {"key": "sg4", "name": "Mixture Outlet (SG4)", "attr": "sg4", "device_class": BinarySensorDeviceClass.RUNNING},
    {"key": "warmwater", "name": "Warm Water", "attr": "warmwater", "device_class": None},
    {"key": "alarm_active", "name": "Alarm Active", "attr": "alarm_active", "device_class": BinarySensorDeviceClass.PROBLEM},
    {"key": "current_heating_pump_state", "name": "Current Heating Pump State", "attr": "current_heating_pump_state", "device_class": None},
    {"key": "current_heating_state", "name": "Current Heating State", "attr": "current_heating_state", "device_class": BinarySensorDeviceClass.HEAT},
    {"key": "active_requests_ww", "name": "Active WW request", "attr": "active_requests_ww", "device_class": None},
]

# Heatloading status sensors
HEATLOADING_SENSOR_DEFS = [
    {"key": "heatloading_active", "name": "Heatloading Active", "attr": "heatloading_active", "device_class": None, "value_fn": lambda d: d.heatloading_status.heatloading_active, "exists_fn": lambda d: d.heatloading_status is not None,},
    {"key": "domestic_hot_water", "name": "Domestic Hot Water", "attr": "domestic_hot_water", "device_class": None, "value_fn": lambda d: d.heatloading_status.configurations.get("domestic_hot_water"), "exists_fn": lambda d: (d.heatloading_status is not None and d.heatloading_status.configurations is not None and "domestic_hot_water" in d.heatloading_status.configurations),},
    {"key": "heatloading_for_heating", "name": "Heatloading for Heating", "attr": "heatloading_for_heating", "device_class": None, "value_fn": lambda d: d.heatloading_status.configurations.get("heatloading_for_heating"), "exists_fn": lambda d: (d.heatloading_status is not None and d.heatloading_status.configurations is not None and "heatloading_for_heating" in d.heatloading_status.configurations),},
]

# Friendly text sensors
FRIENDLY_TEXT_SENSOR_DEFS = [
    {"key": "operation_mode_text", "name": "Operation Mode Text", "value_fn": get_friendly_operation_mode_text},
    {"key": "heating_mode_text", "name": "Heating Mode Text", "value_fn": get_friendly_heating_mode_text},
]

# ----------------------
# Combine all sensors
# ----------------------

sensor_list = []
binary_sensor_list = []

# Numeric sensors
for s in RAW_SENSOR_DEFS:
    attr = s["attr"]
    sensor_list.append(
        EpluconSensorEntityDescription(
            key=s["key"],
            name=s["name"],
            device_class=s.get("device_class"),
            native_unit_of_measurement=s.get("unit"),
            state_class=s.get("state_class"),
            value_fn=lambda device, attr=attr: number(
                getattr(getattr(device.realtime_info, "common", {}), attr, None)
            ),
            exists_fn=lambda device, attr=attr: getattr(getattr(device.realtime_info, "common", {}), attr, None) is not None,
        )
    )

# ON/OFF sensors
for s in ONOFF_SENSOR_DEFS:
    attr = s["attr"]
    binary_sensor_list.append(
        EpluconBinarySensorEntityDescription(
            key=s["key"],
            name=s["name"],
            device_class=s.get("device_class"),
            value_fn=lambda device, attr=attr: boolean(
                getattr(getattr(device.realtime_info, "common", {}), attr, None)
            ),
            exists_fn=lambda device, attr=attr: getattr(getattr(device.realtime_info, "common", {}), attr, None) is not None,
        )
    )

# Heatloading sensors
for s in HEATLOADING_SENSOR_DEFS:
    attr = s["attr"]
    binary_sensor_list.append(
        EpluconBinarySensorEntityDescription(
            key=s["key"],
            name=s["name"],
            device_class=s.get("device_class"),
            value_fn=s.get("value_fn"),
            exists_fn=s.get("exists_fn"),
        )
    )

# Friendly text sensors
for s in FRIENDLY_TEXT_SENSOR_DEFS:
    value_fn = s["value_fn"]
    sensor_list.append(
        EpluconSensorEntityDescription(
            key=s["key"],
            name=s["name"],
            value_fn=value_fn,
            exists_fn=lambda device: getattr(device.realtime_info, "common", None) is not None,
        )
    )

for key, label, unit, device_class in (
    ("heat_buffer_tank_temp", "Heating buffer temperature", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    ("cool_buffer_tank_temp", "Cooling buffer temperature", UnitOfTemperature.CELSIUS, SensorDeviceClass.TEMPERATURE),
    ("source_deltaT", "Source temperature difference", UnitOfTemperature.KELVIN, SensorDeviceClass.TEMPERATURE_DELTA),
    ("production_deltaT", "Production temperature difference", UnitOfTemperature.KELVIN, SensorDeviceClass.TEMPERATURE_DELTA),
    ("annual_total_spf", "Annual SPF", None, None),
    ("compressor_runtime", "Compressor runtime", UnitOfTime.HOURS, SensorDeviceClass.DURATION),
    ("active_program", "Active program", None, None),
    ("active_requests_ww", "Hot water request text", None, None),
    ("platform", "Controller platform", None, None),
):
    sensor_list.append(EpluconSensorEntityDescription(
        key=key, name=label, native_unit_of_measurement=unit, device_class=device_class,
        state_class=SensorStateClass.MEASUREMENT if unit or key == "annual_total_spf" else None,
        entity_registry_enabled_default=key not in ("platform", "active_requests_ww"),
        value_fn=lambda d, k=key: getattr(d.realtime_info.common, k),
        exists_fn=lambda d, k=key: d.realtime_info is not None and getattr(d.realtime_info.common, k) is not None,
    ))

sensor_list.append(EpluconSensorEntityDescription(
    key="heating_status", name="Heating status", device_class=SensorDeviceClass.ENUM,
    options=["off", "on", "emergency", "epex"],
    value_fn=lambda d: {0:"off", 1:"on", 2:"emergency", 3:"epex"}.get(d.realtime_info.common.heating_mode),
    exists_fn=lambda d: d.realtime_info is not None and d.realtime_info.common.heating_mode is not None,
))

for key in (*DEMAND, *PROGRAM_FLAGS):
    binary_sensor_list.append(EpluconBinarySensorEntityDescription(
        key=key, name=key.replace("_", " ").capitalize(),
        entity_registry_enabled_default=key not in DEMAND,
        value_fn=lambda d, k=key: getattr(d.realtime_info.common, k),
        exists_fn=lambda d, k=key: d.realtime_info is not None and getattr(d.realtime_info.common, k) is not None,
    ))

SENSORS = tuple(sensor_list)
BINARY_SENSORS = tuple(binary_sensor_list)


# ------------------------------------------------------------------------------------
# Zone (control panel) sensor definitions
#
# These operate on a ZoneDTO (not a DeviceDTO). Read-only: temperature, humidity,
# battery and signal are pulled from the zones API. See docs/zones-api.md.
# ------------------------------------------------------------------------------------

ZONE_SENSORS = (
    EpluconSensorEntityDescription(
        key="zone_state", name="Zone state", entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda z: z.zone_state, exists_fn=lambda z: z.zone_state is not None,
    ),
    EpluconSensorEntityDescription(
        key="zone_temperature",
        name="Temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda zone: number(zone.current_temperature),
        exists_fn=lambda zone: zone.current_temperature is not None,
    ),
    EpluconSensorEntityDescription(
        key="zone_target_temperature",
        name="Target Temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda zone: number(zone.set_temperature),
        exists_fn=lambda zone: zone.set_temperature is not None,
    ),
    EpluconSensorEntityDescription(
        key="zone_humidity",
        name="Humidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda zone: number(zone.humidity),
        exists_fn=lambda zone: zone.humidity is not None,
    ),
    EpluconSensorEntityDescription(
        key="zone_battery",
        name="Battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda zone: number(zone.battery_level),
        exists_fn=lambda zone: zone.battery_level is not None,
    ),
    # Signal strength here is a 0-100 scale, not dBm, so no SIGNAL_STRENGTH
    # device class (which would imply dBm). Exposed as a plain diagnostic %.
    EpluconSensorEntityDescription(
        key="zone_signal_strength",
        name="Signal Strength",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda zone: number(zone.signal_strength),
        exists_fn=lambda zone: zone.signal_strength is not None,
    ),
    # Plain text (no ENUM device class): the value sets are open/undocumented,
    # and an ENUM sensor raises if a value is outside a declared options list.
    EpluconSensorEntityDescription(
        key="zone_mode",
        name="Mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda zone: zone.mode,
        exists_fn=lambda zone: zone.mode is not None,
    ),
    EpluconSensorEntityDescription(
        key="zone_algorithm",
        name="Regulation",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda zone: zone.algorithm,
        exists_fn=lambda zone: zone.algorithm is not None,
    ),
)

ZONE_BINARY_SENSORS = (
    EpluconBinarySensorEntityDescription(
        key="zone_problem", name="Zone problem", device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda z: {"noAlarm":False, "noCommunication":True, "sensorDamaged":True}.get(z.zone_state),
        exists_fn=lambda z: z.zone_state is not None,
    ),
    EpluconBinarySensorEntityDescription(
        key="zone_relay",
        name="Call for Heat",
        device_class=BinarySensorDeviceClass.RUNNING,
        value_fn=lambda zone: boolean(zone.relay_state),
        exists_fn=lambda zone: zone.relay_state is not None,
    ),
)
