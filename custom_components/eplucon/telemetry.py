from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, HEAT_PUMP_TYPES, HEATLOADING_SENSOR_DEFS, MANUFACTURER
from .zone_entity import zones_of

HEATLOADING_KEYS = {s["key"] for s in HEATLOADING_SENSOR_DEFS}


def discover(hass, entry, add, platform, entity_cls, descriptions, zone_cls, zone_descriptions):
    coordinator = entry.runtime_data
    registry = er.async_get(hass)
    known = set()

    @callback
    def update():
        new = []
        for device in coordinator.data:
            if device.type not in HEAT_PUMP_TYPES:
                continue
            for desc in descriptions:
                uid = f"{device.id}_{desc.key}"
                if uid in known:
                    continue
                if desc.exists_fn(device) or registry.async_get_entity_id(platform, DOMAIN, uid):
                    known.add(uid)
                    new.append(entity_cls(coordinator, device, desc))
        for device, zone in zones_of(coordinator.data):
            for desc in zone_descriptions:
                uid = f"{device.id}_zone_{zone.id}_{desc.key}"
                if uid in known:
                    continue
                if desc.exists_fn(zone) or registry.async_get_entity_id(platform, DOMAIN, uid):
                    known.add(uid)
                    new.append(zone_cls(coordinator, device, zone, desc))
        if new:
            add(new)

    update()
    entry.async_on_unload(coordinator.async_add_listener(update))


class ModuleEntity(CoordinatorEntity):
    def __init__(self, coordinator, device, description):
        super().__init__(coordinator)
        self.module_id = device.id
        self.entity_description = description
        self._attr_name = description.name
        self._attr_unique_id = f"{device.id}_{description.key}"
        self._attr_device_info = {
            "identifiers": {(DOMAIN, device.account_module_index)},
            "manufacturer": MANUFACTURER,
            "model": device.type,
            "name": device.name,
        }

    @property
    def device(self):
        return next((d for d in self.coordinator.data if d.id == self.module_id), None)

    @property
    def available(self):
        device = self.device
        if not super().available or device is None:
            return False
        if self.entity_description.key in HEATLOADING_KEYS:
            return device.heatloading_status is not None
        return device.realtime_info is not None

    def value(self):
        return self.entity_description.value_fn(self.device) if self.available else None
