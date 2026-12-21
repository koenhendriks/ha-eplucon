from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from time import monotonic
from zoneinfo import ZoneInfo

import aiohttp
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.sensor import SensorDeviceClass as Class
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor import SensorStateClass as State
from homeassistant.core import callback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .eplucon_api.limits import ApiError
from .eplucon_api.readings import boolean, number

_LOGGER = logging.getLogger(__name__)
LOCAL = ZoneInfo("Europe/Amsterdam")


@dataclass(frozen=True)
class Metric:
    unit: str | None = None
    device_class: Class | None = None
    state_class: State | None = State.MEASUREMENT
    binary: bool = False
    scale: int = 1


TEMP = Metric("°C", Class.TEMPERATURE)
DELTA = Metric("K", Class.TEMPERATURE_DELTA)
POWER = Metric("W", Class.POWER)
ENERGY = Metric("kWh", Class.ENERGY, state_class=None)
PERCENT = Metric("%")
FLAG = Metric(state_class=None, binary=True)
TEXT = Metric(state_class=None)
TIMESTAMP = Metric(device_class=Class.TIMESTAMP, state_class=None)
MODES = {0: "stop", 1: "fast", 2: "eco", 3: "green"}
PROGRAMS = {
    0: "standby",
    1: "dhw",
    2: "heating",
    3: "cooling",
    4: "pool",
    5: "anti_freeze",
    6: "floor_drying",
}
SOCKET_STATES = {
    0: "available",
    1: "preparing",
    2: "charging",
    3: "available",
    4: "discharging",
    5: "suspended_by_charger",
    6: "suspended_by_car",
    7: "finishing",
    8: "reserved",
    9: "unavailable",
    10: "faulted",
}
AC = dict.fromkeys(("ac_power", "ac_power_l1", "ac_power_l2", "ac_power_l3"), POWER)
PUMP = {
    "active_program": TEXT,
    "state": FLAG,
    "compressor_runtime": Metric("h", Class.DURATION),
    "number_of_starts": Metric(state_class=State.TOTAL),
    "annual_total_spf": Metric(),
    "spf": Metric(),
    "overheating": DELTA,
    "instant_total_elec": POWER,
    "instant_heat": POWER,
    "e_manager_total_import": ENERGY,
    "e_manager_total_export": ENERGY,
}
FAMILIES = {
    "thermostat": {
        **dict.fromkeys(
            (
                "temperature",
                "target_temperature",
                "target_temperature_minimum",
                "target_temperature_maximum",
                "floor_temperature",
            ),
            Metric("°C", Class.TEMPERATURE, scale=10),
        ),
        "humidity": Metric("%", Class.HUMIDITY, scale=10),
        "mode": TEXT,
        "state": FLAG,
        "is_window_open": FLAG,
        "dew_point": FLAG,
    },
    "heat_pump": PUMP,
    "heat_pump_cm_module": PUMP,
    "heat_pump_supervisor": PUMP,
    "heat_pump_e_source": {
        "state": TEXT,
        "source_setpoint": TEMP,
        "block_manifold_deltat": DELTA,
        "defrost_active": FLAG,
    },
    "e_net_controller": {
        "fan_speed": PERCENT,
        "mode": TEXT,
        "defrost_active": FLAG,
        "deltat": DELTA,
    },
    "energy_meter": AC,
    "inverter": {
        **AC,
        "pv_power_total": POWER,
        "bat_power_total": POWER,
        "soc": PERCENT,
        "battery_soc": PERCENT,
    },
    "car_charger": {
        "sockets_power": POWER,
        "ac_power": POWER,
        "sockets_soc": PERCENT,
        "sockets_state": TEXT,
        "sockets_locked": FLAG,
        "ac_charged_total": ENERGY,
        "ac_discharged_total": ENERGY,
    },
    "ventilation": {
        "supply_airflow": Metric("m³/h", Class.VOLUME_FLOW_RATE),
        "exhaust_airflow": Metric("m³/h", Class.VOLUME_FLOW_RATE),
        "room_air_co2": Metric("ppm", Class.CO2),
        "bypass": FLAG,
    },
    "fancoil": dict.fromkeys(
        (
            "fan_running",
            "heat_valve_open",
            "cool_valve_open",
            "elec_heater_active",
            "condens_pump_running",
        ),
        FLAG,
    ),
    "solax_charger": {"charging_mode": TEXT, "charger_status": TEXT},
    "solax_inverter": {"tomorrow_yield": Metric("kWh", Class.ENERGY, state_class=None)},
    "weather": {"temperature": TEMP},
    "monthly": dict.fromkeys(
        ("consumed_energy", "delivered_heat", "delivered_cooling"),
        Metric("kWh", Class.ENERGY, state_class=None),
    ),
}


def metric(kind, key):
    if key == "last_reading":
        return TIMESTAMP
    fields = FAMILIES.get(kind, {})
    if key in fields:
        return fields[key]
    if fields is PUMP:
        if key.endswith("_pressure"):
            return Metric("bar", Class.PRESSURE)
        if key.endswith("_deltat"):
            return DELTA
        if key.endswith("_program_active"):
            return FLAG
    if fields is PUMP or kind in (
        "heat_pump_e_source",
        "e_net_controller",
        "ventilation",
        "fancoil",
    ):
        if key.endswith("_temp"):
            return TEMP
    return None


def decode(kind, key, spec, raw):
    if raw is None or isinstance(raw, (dict, list)):
        return None
    if spec.binary:
        return boolean(raw)
    if spec is TIMESTAMP:
        return raw
    if spec is TEXT:
        mapping = {
            "charging_mode": MODES,
            "active_program": PROGRAMS,
            "sockets_state": SOCKET_STATES,
            "charger_status": {0: "available"},
        }.get(key)
        if kind == "e_net_controller":
            mapping = {0: "summer", 1: "winter"}
        if kind == "heat_pump_e_source":
            mapping = {0: "off", 1: "on", 2: "emergency"}
        return mapping.get(number(raw)) if mapping else str(raw)
    value = number(raw)
    return None if value is None else value / spec.scale


class Sources:
    def __init__(self, client, options):
        self.api = client
        self.options = options
        self.customer_id = options.get("customer_id")
        self.connect_ids = set()
        self.solax_ids = set()
        self.samples = {}
        self.cache = {}
        self.stamps = {}
        self.failed = set()
        self.next_poll = 0

    async def read(self, key, seconds, method, *args):
        now = monotonic()
        if key in self.cache and now < self.cache[key][0]:
            return self.cache[key][1]
        try:
            value = await method(*args)
        except (ApiError, aiohttp.ClientError, TimeoutError, ValueError) as err:
            if key not in self.failed:
                _LOGGER.warning("Eplucon %s unavailable (%s)", key[0], type(err).__name__)
            self.failed.add(key)
            return None
        self.failed.discard(key)
        self.cache[key] = (now + seconds, value)
        return value

    async def refresh(self, devices):
        if not self.options or monotonic() < self.next_poll:
            return
        self.cache = {k: v for k, v in self.cache.items() if v[0] > monotonic()}
        samples = {}
        now = dt_util.utcnow().astimezone(LOCAL)
        if self.options.get("monthly_energy"):
            last = now.date().replace(day=1) - timedelta(days=1)
            for device in devices:
                if device.type != "heat_pump":
                    continue
                rows = await self.read(
                    ("monthly", device.id, last),
                    14400,
                    self.api.monthly_energy,
                    device.id,
                    last.year,
                    last.month,
                )
                if rows is not None:
                    values = next(
                        (r for r in rows if r.get("datefield") == last.replace(day=1).isoformat()),
                        {},
                    )
                    samples[f"monthly_{device.id}"] = (
                        device.name,
                        "monthly",
                        {
                            **{k: values.get(k) for k in FAMILIES["monthly"]},
                            "period": last.strftime("%Y-%m"),
                            "parent": device.account_module_index,
                        },
                    )
        for family in ("connect", "solax"):
            if not self.options.get(family):
                continue
            connect = family == "connect"
            if connect:
                devices = await self.read(
                    (family,), 300, self.api.get_connect_devices, self.customer_id
                )
            else:
                devices = await self.read((family,), 300, self.api.get_solax_devices)
            if devices is None:
                continue
            selected = self.options.get(f"{family}_ids")
            ids = set()
            for item in devices:
                resource = item.get("id")
                if type(resource) is not int or resource < 1:
                    continue
                if selected and resource not in selected:
                    continue
                stamp = item.get("statistics_updated_at")
                if connect:
                    kind = item.get("type")
                    if (
                        not isinstance(kind, str)
                        or kind not in FAMILIES
                        or kind.startswith("solax_")
                        or kind in ("weather", "monthly")
                    ):
                        continue
                    ids.add((kind, resource))
                    uid = f"connect_{self.customer_id or 'own'}_{kind}_{resource}"
                    args = (self.api.connect_statistics, kind, resource, self.customer_id)
                else:
                    kind = (
                        "solax_inverter"
                        if item.get("solax_device_type_id") == 1
                        else "solax_charger"
                    )
                    ids.add(resource)
                    uid = f"solax_{resource}"
                    args = (self.api.solax_latest, resource)
                key = (family, uid)
                if self.stamps.get(uid) != stamp or not stamp:
                    self.cache.pop(key, None)
                self.stamps[uid] = stamp
                data = await self.read(key, 3600, *args)
                values = {}
                if isinstance(data, dict):
                    raw_time = stamp or data.get("timestamp")
                    parsed = dt_util.parse_datetime(raw_time) if isinstance(raw_time, str) else None
                    if parsed and parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=LOCAL)
                    values["last_reading"] = parsed
                    if parsed and -300 <= (now.timestamp() - parsed.timestamp()) <= 1800:
                        values.update(
                            {
                                k: v
                                for k, v in data.items()
                                if k != "last_reading" and metric(kind, k)
                            }
                        )
                if kind == "solax_inverter":
                    values["tomorrow_yield"] = await self.read(
                        ("forecast", uid, now.date()), 14400, self.api.solax_forecast, resource
                    )
                samples[uid] = (
                    item.get("name") or f"{kind.replace('_', ' ').title()} {resource}",
                    kind,
                    values,
                )
            if connect:
                self.connect_ids = ids
            else:
                self.solax_ids = ids
        if self.options.get("weather"):
            rows = await self.read(
                ("weather",),
                14400,
                self.api.weather,
                now.date(),
                now.date() + timedelta(days=2),
                self.options.get("town"),
            )
            if rows is not None:
                hour = now.strftime("%Y-%m-%d %H")
                matches = [
                    r
                    for r in rows
                    if str(r.get("weather_date", "")).replace("T", " ").startswith(hour)
                ]
                samples["weather"] = (
                    "Eplucon weather",
                    "weather",
                    {"temperature": matches[0].get("temperature") if len(matches) == 1 else None},
                )
        self.samples = samples
        self.next_poll = monotonic() + 300


class SourceEntity(CoordinatorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, uid, name, kind, key, spec):
        super().__init__(coordinator)
        self.uid, self.kind, self.key, self.spec = uid, kind, key, spec
        self._attr_unique_id = f"{uid}_{key}"
        self._attr_name = key.replace("_", " ").capitalize()
        self._attr_device_info = {
            "identifiers": {(DOMAIN, uid)},
            "name": name,
            "manufacturer": "Eplucon",
            "model": kind,
        }
        if kind == "monthly":
            self._attr_device_info = {
                "identifiers": {(DOMAIN, coordinator.sources.samples[uid][2]["parent"])}
            }
            self._attr_name = f"Last month {key.replace('_', ' ')}"
            self._attr_entity_registry_enabled_default = False
        self._attr_device_class = spec.device_class
        self._attr_state_class = spec.state_class
        self._attr_native_unit_of_measurement = spec.unit

    @property
    def available(self):
        return super().available and self.uid in self.coordinator.sources.samples

    @property
    def extra_state_attributes(self):
        if self.kind == "monthly" and self.available:
            return {"period": self.coordinator.sources.samples[self.uid][2]["period"]}
        return None

    def reading(self):
        sample = self.coordinator.sources.samples.get(self.uid)
        return decode(self.kind, self.key, self.spec, sample[2].get(self.key)) if sample else None


class SourceSensor(SourceEntity, SensorEntity):
    native_value = property(SourceEntity.reading)


class SourceBinary(SourceEntity, BinarySensorEntity):
    is_on = property(SourceEntity.reading)


def discover_sources(entry, add, binary):
    seen = set()
    coordinator = entry.runtime_data
    cls = SourceBinary if binary else SourceSensor

    @callback
    def update():
        entities = []
        for uid, (name, kind, values) in coordinator.sources.samples.items():
            for key, raw in values.items():
                spec = metric(kind, key)
                if not spec or binary != spec.binary or (uid, key) in seen:
                    continue
                if decode(kind, key, spec, raw) is not None:
                    seen.add((uid, key))
                    entities.append(cls(coordinator, uid, name, kind, key, spec))
        if entities:
            add(entities)

    update()
    entry.async_on_unload(coordinator.async_add_listener(update))
