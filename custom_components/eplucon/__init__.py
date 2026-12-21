from __future__ import annotations

import logging

import aiohttp
from dacite import from_dict
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)

from .const import (
    CONF_API_ENDPOINT,
    CONF_API_TOKEN,
    CONF_USE_MOCK_DATA,
    CONF_WEB_PASSWORD,
    CONF_WEB_TWO_FACTOR,
    CONF_WEB_USERNAME,
    DOMAIN,
    EPLUCON_PORTAL_URL,
    HEAT_PUMP_TYPES,
    MANUFACTURER,
    PLATFORMS,
    SUPPORTED_TYPES,
    ZONE_CONTROLLER_TYPES,
)
from .control_entity import WEB_COORDINATORS
from .coordinator import EpluconCoordinator, budget_for
from .eplucon_api.DTO.DeviceDTO import stored_device
from .eplucon_api.eplucon_client import (
    BASE_URL,
    ApiAuthError,
    ApiError,
    DeviceDTO,
    EpluconApi,
)
from .eplucon_api.web_control import EpluconWebControl, portal_url_from_api
from .services import async_setup_services
from .web_coordinator import EpluconWebCoordinator, session_store

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Mock data was briefly selected by pointing the API endpoint at this host,
# which could only ever fail: the host does not resolve. Entries still holding
# it are moved over to the developer options switch at setup.
LEGACY_MOCK_ENDPOINT = "https://mock.test"


# ----------------------------
# Helper functions
# ----------------------------


async def device_dict_to_dto(device: DeviceDTO | dict) -> DeviceDTO:
    """Build a fresh DeviceDTO from a module stored in the config entry.

    Always a new object: the refresh fills in its realtime values, and doing
    that on the object held in entry.data got them saved with the entry.
    """
    return from_dict(data_class=DeviceDTO, data=stored_device(device))


def _device_id(device) -> object:
    """Return the module id from a stored dict or a DeviceDTO."""
    return device["id"] if isinstance(device, dict) else device.id


async def _ensure_supported_devices(hass: HomeAssistant, entry: ConfigEntry, client) -> None:
    """Merge in supported modules missing from the stored config entry.

    Older versions only stored heat_pump modules, so zone controllers added
    to an account (or supported by a newer release) never appeared. Re-fetch
    the module list at setup and add any supported module we don't have yet.
    """
    try:
        fetched = await client.get_devices()
    except ApiAuthError as err:
        raise ConfigEntryAuthFailed from err
    except (ApiError, aiohttp.ClientError, TimeoutError):
        _LOGGER.warning("Could not refresh Eplucon module list at setup", exc_info=True)
        return

    existing = list(entry.data.get("devices", []))
    existing_ids = {_device_id(d) for d in existing}

    missing = [
        stored_device(dev)
        for dev in fetched
        if dev.type in SUPPORTED_TYPES and dev.id not in existing_ids
    ]

    if not missing:
        return

    _LOGGER.info(
        "Adding %d newly supported Eplucon module(s) to the config entry: %s",
        len(missing),
        [(d["id"], d["type"]) for d in missing],
    )
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "devices": existing + missing}
    )


def _migrate_legacy_mock_endpoint(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Turn an endpoint pointing at the old mock host into the mock switch."""
    endpoint = (entry.data.get(CONF_API_ENDPOINT) or "").rstrip("/")
    if endpoint != LEGACY_MOCK_ENDPOINT:
        return

    _LOGGER.warning(
        "The API endpoint was set to %s, which does not resolve. Mock data is "
        "now a switch under Developer tools in the integration options; "
        "enabling it and restoring the default endpoint",
        LEGACY_MOCK_ENDPOINT,
    )
    hass.config_entries.async_update_entry(
        entry,
        data={
            **entry.data,
            CONF_API_ENDPOINT: BASE_URL,
            CONF_USE_MOCK_DATA: True,
        },
    )


def _drop_stored_snapshots(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Strip the realtime values and zones older versions stored per module."""
    devices = entry.data.get("devices", [])
    stored = [stored_device(device) for device in devices]
    if stored == devices:
        return

    hass.config_entries.async_update_entry(entry, data={**entry.data, "devices": stored})


# ----------------------------
# Setup entry
# ----------------------------


async def async_setup(hass, config):
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Eplucon from a config entry."""
    _migrate_legacy_mock_endpoint(hass, entry)
    _drop_stored_snapshots(hass, entry)

    api_token = entry.data[CONF_API_TOKEN]
    api_endpoint = entry.data.get(CONF_API_ENDPOINT, BASE_URL)
    use_mock_data = entry.data.get(CONF_USE_MOCK_DATA, False)

    session = None if use_mock_data else async_get_clientsession(hass)
    client = EpluconApi(
        api_token,
        api_endpoint,
        session,
        use_mock_data=use_mock_data,
        budget=budget_for(hass, api_endpoint, use_mock_data),
    )

    hass.data.setdefault(DOMAIN, {})

    # Pick up modules (e.g. zone controllers) not present in an older entry.
    if not entry.data.get("sources", {}).get("customer_id"):
        await _ensure_supported_devices(hass, entry, client)
    devices = entry.data["devices"]

    await register_devices(devices, entry, hass)

    coordinator = EpluconCoordinator(hass, entry, client)
    entry.runtime_data = coordinator
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator

    await _async_setup_web_control(hass, entry, api_endpoint, use_mock_data)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Registered last: the migrations above update the entry themselves.
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    return True


async def _async_setup_web_control(
    hass: HomeAssistant, entry: ConfigEntry, api_endpoint: str, use_mock_data: bool
) -> None:
    """Start web control when its login is configured; it never blocks setup."""
    store = session_store(hass)
    username = entry.data.get(CONF_WEB_USERNAME)
    password = entry.data.get(CONF_WEB_PASSWORD)
    if not username or not password:
        await store.async_remove()
        return

    saved = await store.async_load() or {}
    cookies = saved.get("cookies") if saved.get("username") == username else None

    def save_cookies(new: dict[str, str]) -> None:
        store.async_delay_save(lambda: {"username": username, "cookies": new}, 1)

    # Its own cookie jar: the portal login must not leak into the session
    # Home Assistant shares between integrations.
    session = (
        None if use_mock_data else async_create_clientsession(hass, cookie_jar=aiohttp.CookieJar())
    )
    client = EpluconWebControl(
        portal_url_from_api(api_endpoint),
        username,
        password,
        session,
        two_factor=entry.data.get(CONF_WEB_TWO_FACTOR),
        cookies=cookies,
        on_cookies=save_cookies,
        use_mock_data=use_mock_data,
    )

    devices = [await device_dict_to_dto(d) for d in entry.data["devices"]]
    web_coordinator = EpluconWebCoordinator(
        hass,
        entry,
        client,
        [device for device in devices if device.type in HEAT_PUMP_TYPES],
        [device for device in devices if device.type in ZONE_CONTROLLER_TYPES],
        hass.data[DOMAIN][entry.entry_id],
    )
    # Not the first-refresh variant: a portal hiccup leaves the controls
    # unavailable until the next poll instead of failing the whole entry.
    await web_coordinator.async_refresh()

    hass.data[DOMAIN].setdefault(WEB_COORDINATORS, {})[entry.entry_id] = web_coordinator
    # The latest session cookies, for a restart that comes back within the
    # portal's 2 hour session lifetime.
    entry.async_on_unload(lambda: save_cookies(client.session_cookies()))


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply a changed token, endpoint or update interval from the options."""
    await hass.config_entries.async_reload(entry.entry_id)


# ----------------------------
# Device registry
# ----------------------------


async def register_devices(devices, entry, hass):
    registry = device_registry.async_get(hass)

    for device in devices:
        device = await device_dict_to_dto(device)

        registry.async_get_or_create(
            configuration_url=EPLUCON_PORTAL_URL,
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, device.account_module_index)},
            manufacturer=MANUFACTURER,
            suggested_area="Utility Room",
            name=device.name,
            model=device.type,
        )


# ----------------------------
# Unload
# ----------------------------


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        hass.data[DOMAIN].get(WEB_COORDINATORS, {}).pop(entry.entry_id, None)

    return unload_ok
