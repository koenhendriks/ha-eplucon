from homeassistant.components.binary_sensor import BinarySensorEntity

from .const import BINARY_SENSORS, ZONE_BINARY_SENSORS
from .sources import discover_sources
from .telemetry import ModuleEntity, discover
from .zone_entity import EpluconZoneEntity


async def async_setup_entry(hass, entry, async_add_entities):
    discover_sources(entry, async_add_entities, True)
    discover(
        hass,
        entry,
        async_add_entities,
        "binary_sensor",
        EpluconBinarySensorEntity,
        BINARY_SENSORS,
        EpluconZoneBinarySensorEntity,
        ZONE_BINARY_SENSORS,
    )


class EpluconZoneBinarySensorEntity(EpluconZoneEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        zone = self.zone
        return self.entity_description.value_fn(zone) if zone is not None else None


class EpluconBinarySensorEntity(ModuleEntity, BinarySensorEntity):
    @property
    def is_on(self) -> bool | None:
        return self.value()
