from homeassistant.components.sensor import SensorEntity

from .const import SENSORS, ZONE_SENSORS
from .sources import discover_sources
from .telemetry import ModuleEntity, discover
from .zone_entity import EpluconZoneEntity


async def async_setup_entry(hass, entry, async_add_entities):
    discover_sources(entry, async_add_entities, False)
    discover(
        hass,
        entry,
        async_add_entities,
        "sensor",
        EpluconSensorEntity,
        SENSORS,
        EpluconZoneSensorEntity,
        ZONE_SENSORS,
    )


class EpluconZoneSensorEntity(EpluconZoneEntity, SensorEntity):
    @property
    def native_value(self):
        zone = self.zone
        return self.entity_description.value_fn(zone) if zone is not None else None


class EpluconSensorEntity(ModuleEntity, SensorEntity):
    @property
    def native_value(self):
        return self.value()
