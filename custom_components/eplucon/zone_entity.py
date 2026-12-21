from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator
from typing import Optional

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, ZONE_CONTROLLER_TYPES
from .eplucon_api.DTO.DeviceDTO import DeviceDTO
from .eplucon_api.DTO.ZoneDTO import ZoneDTO

_LOGGER = logging.getLogger(__name__)


def zones_of(devices: Iterable[DeviceDTO] | None) -> Iterator[tuple[DeviceDTO, ZoneDTO]]:
    """Every zone of every zone controller in the API coordinator's data, with its controller."""
    for device in devices or []:
        if device.type in ZONE_CONTROLLER_TYPES:
            for zone in device.zones or []:
                yield device, zone


class EpluconZoneEntity(CoordinatorEntity):
    """Base for entities backed by a single zone of a zones controller.

    Each zone is modelled as its own HA device (a room / control panel),
    linked to the controller module via ``via_device``.
    """

    # Every zone repeats the same entity descriptions, so the entity name on
    # its own ("Temperature") is not unique across zones. Let HA prefix the
    # zone device name: sensor.woonkamer_temperature rather than
    # sensor.temperature_3, whose numbering depends on the order the API
    # happened to return the zones in when the registry entries were created.
    _attr_has_entity_name = True

    def __init__(self, coordinator, device: DeviceDTO, zone: ZoneDTO, entity_description) -> None:
        super().__init__(coordinator)
        self._module_id = device.id
        self._module_index = device.account_module_index
        self._zone_id = zone.id
        self._zone_name = zone.name
        # The name comes from entity_description; setting _attr_name as well
        # would only duplicate it.
        self.entity_description = entity_description
        self._attr_unique_id = f"{device.id}_zone_{zone.id}_{entity_description.key}"

        _LOGGER.debug(
            "Created zone entity %s for zone %s with unique_id %s",
            entity_description.name,
            self._zone_name,
            self._attr_unique_id,
        )

    @property
    def zone(self) -> Optional[ZoneDTO]:
        """Return the current ZoneDTO from the latest coordinator data."""
        for device in self.coordinator.data:
            if device.id != self._module_id or not device.zones:
                continue
            for zone in device.zones:
                if zone.id == self._zone_id:
                    return zone
        return None

    @property
    def available(self) -> bool:
        """Report unavailable while the zone is missing from the data.

        Without this a zone that drops out (dead control-panel battery, lost
        wireless link) would read as a plain ``off`` on the binary sensors,
        which is indistinguishable from the zone genuinely not calling for
        heat.
        """
        return super().available and self.zone is not None

    @property
    def device_info(self) -> dict:
        """Return per-zone device info, linked to the controller module."""
        link = {"via_device": (DOMAIN, self._module_index)}
        if (hass := getattr(self.coordinator, "hass", None)) is not None and hasattr(
            dr.DeviceRegistry, "async_get_device_by_identifier"
        ):
            parent = dr.async_get(hass).async_get_device_by_identifier(
                (DOMAIN, self._module_index), self.coordinator.config_entry.entry_id
            )
            if parent:
                link = {"via_device_id": parent.id}
        return {
            "identifiers": {(DOMAIN, f"{self._module_index}_zone_{self._zone_id}")},
            "name": self._zone_name,
            "manufacturer": MANUFACTURER,
            "model": "Zone control panel",
            **link,
        }
