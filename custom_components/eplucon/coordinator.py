from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import timedelta

import aiohttp
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_SCAN_INTERVAL, DOMAIN, HEAT_PUMP_TYPES, ZONE_CONTROLLER_TYPES
from .eplucon_api.DTO.DeviceDTO import DeviceDTO, stored_device
from .eplucon_api.limits import (
    ApiAuthError,
    ApiError,
    InstallationRejected,
    RequestBudget,
)
from .sources import Sources

_LOGGER = logging.getLogger(__name__)
STALE_DATA_GRACE = timedelta(minutes=30)


def budget_for(hass, endpoint, mock):
    if mock:
        return RequestBudget()
    budgets = hass.data.setdefault(DOMAIN, {}).setdefault("budgets", {})
    return budgets.setdefault(endpoint.rstrip("/"), RequestBudget())


class EpluconCoordinator(DataUpdateCoordinator[list[DeviceDTO]]):
    def __init__(self, hass, entry, client):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Eplucon devices",
            update_interval=timedelta(
                seconds=max(30, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            ),
        )
        self.client = client
        self.sources = Sources(client, entry.data.get("sources", {}))
        self.devices = [DeviceDTO(**stored_device(d)) for d in entry.data["devices"]]
        self.failures: dict[tuple[int, str], float] = {}
        self.blocked: set[int] = set()
        self.next_zone_read: dict[int, float] = {}
        self.next_inventory = time.monotonic() + 10800
        self.retry_after = None
        self.pending_inventory = set()

    async def _read(self, device, attr, fetch, previous):
        key = (device.id, attr)
        now = time.monotonic()
        if key in self.pending_inventory:
            return None
        if attr == "zones" and now < self.next_zone_read.get(device.id, 0):
            return previous
        try:
            result = await fetch(device.id)
        except ApiAuthError as err:
            raise ConfigEntryAuthFailed("Invalid Eplucon token") from err
        except InstallationRejected:
            self.blocked.add(device.id)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"installation_{device.id}",
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key="installation_rejected",
                translation_placeholders={"module": str(device.id)},
            )
            return None
        except (ApiError, aiohttp.ClientError, TimeoutError) as err:
            if key not in self.failures:
                _LOGGER.warning(
                    "Eplucon module %s lost %s (%s)", device.id, attr, type(err).__name__
                )
            started = self.failures.setdefault(key, now)
            if isinstance(err, ApiError):
                if err.retry_after:
                    self.retry_after = min(self.retry_after or err.retry_after, err.retry_after)
                if err.status in (403, 404, 422):
                    self.pending_inventory.add(key)
                    if err.status == 404:
                        self.next_inventory = min(self.next_inventory, now + 60)
                    return None
            if now - started < STALE_DATA_GRACE.total_seconds():
                return previous
            return None
        if self.failures.pop(key, None) is not None:
            _LOGGER.info("Eplucon module %s recovered %s", device.id, attr)
        if attr == "zones" and not self.client._mock:
            self.next_zone_read[device.id] = now + 900
        return result

    async def _async_update_data(self):
        now = time.monotonic()
        if not self.sources.customer_id and now >= self.next_inventory:
            self.next_inventory = now + 10800
            try:
                self.devices = await self.client.get_devices()
                self.pending_inventory.clear()
            except ApiAuthError as err:
                raise ConfigEntryAuthFailed from err
            except (ApiError, aiohttp.ClientError, TimeoutError):
                self.next_inventory = now + 300

        previous = {d.id: d for d in self.data or []}
        devices = []
        self.retry_after = None
        for base in self.devices:
            device = replace(base)
            old = previous.get(device.id, device)
            if device.type in HEAT_PUMP_TYPES:
                if device.id not in self.blocked:
                    device.realtime_info = await self._read(
                        device, "realtime", self.client.get_realtime_info, old.realtime_info
                    )
                    if device.id not in self.blocked:
                        device.heatloading_status = await self._read(
                            device,
                            "heatloading",
                            self.client.get_heatpump_heatloading_status,
                            old.heatloading_status,
                        )
                    if device.id in self.blocked:
                        device.realtime_info = None
                    elif device.realtime_info and (device.id, "realtime") not in self.failures:
                        ir.async_delete_issue(self.hass, DOMAIN, f"installation_{device.id}")
            elif device.type in ZONE_CONTROLLER_TYPES:
                if device.id not in self.blocked:
                    device.zones = await self._read(
                        device, "zones", self.client.get_zones, old.zones
                    )
            else:
                continue
            devices.append(device)
        try:
            await self.sources.refresh([d for d in devices if d.id not in self.blocked])
        except ApiAuthError as err:
            raise ConfigEntryAuthFailed from err
        if (
            self.data is None
            and not self.sources.samples
            and self.failures
            and not self.blocked
            and not any(
                d.realtime_info or d.zones is not None or d.heatloading_status for d in devices
            )
        ):
            raise UpdateFailed("Eplucon unreachable", retry_after=self.retry_after)
        return devices
