import aiohttp
import voluptuous as vol
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import service

from .const import DOMAIN
from .eplucon_api.limits import ApiAuthError, ApiError

REPORTS = (
    "module_history",
    "monthly_energy",
    "connect_summary",
    "connect_detail",
    "solax_history",
    "battery_report",
    "weather",
)
SCHEMA = vol.Schema(
    {
        vol.Required("config_entry_id"): str,
        vol.Required("report"): vol.In(REPORTS),
        vol.Optional("resource_id"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        vol.Optional("device_type"): str,
        vol.Optional("period", default="day"): vol.In(("day", "month", "year")),
        vol.Optional("month"): vol.All(vol.Coerce(int), vol.Range(min=1, max=12)),
        vol.Optional("year"): vol.All(vol.Coerce(int), vol.Range(min=2000, max=9999)),
        vol.Optional("start"): cv.date,
        vol.Optional("end"): cv.date,
    }
)


async def report(entry, data):
    coordinator = entry.runtime_data
    api = coordinator.client
    kind = data["report"]
    resource = data.get("resource_id")
    year, month = data.get("year"), data.get("month")
    start, end = data.get("start"), data.get("end")
    if start and end and not 0 <= (end - start).days <= 31:
        raise ServiceValidationError("Select a period of up to 31 days")
    if kind == "weather":
        if not start or not end:
            raise ServiceValidationError("Weather requires start and end dates")
        return await api.weather(start, end, entry.data.get("sources", {}).get("town"))
    if kind in ("module_history", "monthly_energy"):
        if resource not in {d.id for d in coordinator.data}:
            raise ServiceValidationError("Select a configured module")
        if kind == "monthly_energy":
            if not year:
                raise ServiceValidationError("Select a year")
            return await api.monthly_energy(resource, year, month)
        return await api.module_history(resource, data["period"], month, year)
    if kind.startswith("connect_"):
        device_type = data.get("device_type")
        if (device_type, resource) not in coordinator.sources.connect_ids:
            raise ServiceValidationError("Select a configured Connect device and type")
        if bool(start) != bool(end):
            raise ServiceValidationError("Select both start and end dates")
        return await api.connect_statistics(
            device_type,
            resource,
            view=kind.removeprefix("connect_"),
            start=start,
            end=end,
            customer_id=coordinator.sources.customer_id,
        )
    if resource not in coordinator.sources.solax_ids:
        raise ServiceValidationError("Select a configured Solax device")
    if kind == "battery_report":
        if not start:
            raise ServiceValidationError("Select a report date")
        return await api.battery_report(resource, start)
    return await api.solax_history(resource, month, year)


@callback
def async_setup_services(hass):
    async def get_report(call):
        entry = service.async_get_config_entry(hass, DOMAIN, call.data["config_entry_id"])
        try:
            rows = await report(entry, call.data)
        except ApiAuthError as err:
            entry.async_start_reauth(hass)
            raise HomeAssistantError("Replace the Eplucon token") from err
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except (ApiError, aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError("Eplucon report unavailable") from err
        if len(rows) > 10000:
            raise ServiceValidationError("Too many readings, select a shorter period")
        return {"rows": rows}

    hass.services.async_register(
        DOMAIN, "get_report", get_report, schema=SCHEMA, supports_response=SupportsResponse.ONLY
    )
