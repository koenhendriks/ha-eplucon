from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import aiohttp

from .DTO.DeviceDTO import DeviceDTO
from .DTO.HeatLoadingDTO import HeatLoadingDTO
from .DTO.RealtimeInfoDTO import RealtimeInfoDTO
from .DTO.ZoneDTO import ZoneDTO
from .limits import (
    ApiAuthError,
    ApiError,
    InstallationRejected,
    RequestBudget,
    retry_seconds,
)
from .readings import boolean, number, realtime

BASE_URL = "https://portaal.eplucon.nl/api/v2"

# Fixtures served instead of the portal when the client is mocked. Enabled
# through the "Developer tools" section of the config flow, never by URL: a
# mock endpoint would still have to resolve in DNS. See README "Mock data".
MOCK_DIR = Path(__file__).parent / "mock"

# The zones endpoint answers 406 "Account is not a zone-controller" for a
# module that has no zones. See docs/zones-api.md section 2.
HTTP_NOT_ACCEPTABLE = 406

_LOGGER = logging.getLogger(__package__)


class EpluconApi:
    """Client to talk to the Eplucon API."""

    def __init__(
        self,
        api_token: str,
        api_endpoint: str | None = None,
        session: aiohttp.ClientSession | None = None,
        use_mock_data: bool = False,
        budget: RequestBudget | None = None,
    ) -> None:
        self._base = (api_endpoint or BASE_URL).rstrip("/")
        self._mock = use_mock_data
        self.budget = budget or RequestBudget()

        if session is None and not self._mock:
            raise RuntimeError("aiohttp ClientSession is required")

        self._session = session
        # Modules the zones endpoint has already rejected with a 406, so the
        # warning is logged once instead of on every coordinator refresh.
        self._not_a_zone_controller: set[int] = set()
        self._headers = {
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "Authorization": f"Bearer {api_token}",
        }

        if self._mock:
            _LOGGER.warning(
                "Eplucon mock data is enabled: no request will reach the "
                "portal, all data is read from %s. Turn this off under "
                "Developer tools in the integration options.",
                MOCK_DIR,
            )

        _LOGGER.debug(
            "Initialized Eplucon API client (endpoint=%s, mock=%s)",
            self._base,
            self._mock,
        )

    async def exchange_token(self, username: str, password: str) -> str:
        # Never pass portal passwords to a custom API endpoint or redirect.
        if self._base != BASE_URL:
            raise ApiError("Login requires the official portal", 422)
        url = f"{BASE_URL}/auth/login"
        self.budget.reserve(url)
        if self._mock:
            return "mock-api-token"
        async with asyncio.timeout(15):
            async with self._session.post(
                url,
                json={"username": username, "password": password},
                headers={"Accept": "application/json"},
                allow_redirects=False,
            ) as response:
                if response.status == 401:
                    raise ApiAuthError("Login failed")
                if response.status == 429:
                    delay = retry_seconds(response.headers.get("Retry-After")) or 60
                    self.budget.defer(url, 429, delay)
                    raise ApiError("Login rate limited", 429, delay)
                if response.status != 200:
                    raise ApiError("Login unavailable", response.status)
                try:
                    data = await response.json(content_type=None)
                except ValueError:
                    raise ApiError("Invalid login response") from None
        if not isinstance(data, dict) or data.get("login") is not True:
            raise ApiAuthError("Login failed")
        token = data.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise ApiError("Missing access token")
        self._headers["Authorization"] = f"Bearer {token}"
        return token

    async def _request(
        self, url: str, fixture: str, module_id: int | None = None
    ) -> tuple[int, Any]:
        path = url.partition("?")[0]
        self.budget.reserve(path)
        if self._mock:
            status, data = await self._read_fixture(fixture, module_id)
            headers = data.pop("http_headers", {}) if isinstance(data, dict) else {}
            if isinstance(data, dict) and "http_body" in data:
                data = data["http_body"]
        else:
            async with asyncio.timeout(15):
                async with self._session.get(
                    url, headers=self._headers, allow_redirects=False
                ) as response:
                    status = response.status
                    headers = response.headers
                    try:
                        data = await response.json(content_type=None)
                    except (aiohttp.ClientError, ValueError):
                        data = None

        code = self._error_code(data) if status == 200 else status
        if code is None:
            code = 200
        if code == 401:
            raise ApiAuthError("Invalid API token")
        if code == 406 and fixture == "get_zones":
            return code, data
        if code != 200:
            delay = retry_seconds(headers.get("Retry-After"))
            invalid = (
                isinstance(data, dict)
                and str(data.get("message", "")).strip().lower() == "invalid account"
            )
            message = f"{fixture} failed ({code})"
            if module_id is not None:
                message += f" for module {module_id}"
            if invalid:
                message += ": Invalid account"
            if code == 503 and invalid and "Retry-After" not in headers:
                raise InstallationRejected(message, code)
            if code in (429, 503):
                delay = delay or 60
                self.budget.defer(path, code, delay)
            raise ApiError(message, code, delay)
        return status, data

    @staticmethod
    async def _read_fixture(fixture: str, module_id: int | None = None) -> tuple[int, Any]:
        """Load a mock response from ./mock.

        A per-module file (`get_zones.1007331.json`) wins over the shared
        `get_zones.json`, so one mock account can hold modules that answer
        differently. Fixtures are read on every call, so editing one takes
        effect on the next coordinator refresh without a restart.

        A fixture may carry an `http_status` key to mock a non-200 response;
        it is stripped before the body is handed back.
        """
        candidates = []
        if module_id is not None:
            candidates.append(MOCK_DIR / f"{fixture}.{module_id}.json")
        candidates.append(MOCK_DIR / f"{fixture}.json")

        path = await asyncio.to_thread(lambda: next((c for c in candidates if c.is_file()), None))
        if path is None:
            raise ApiError(
                f"No mock fixture for {fixture}, expected one of: "
                + ", ".join(str(c) for c in candidates)
            )

        loop = asyncio.get_running_loop()
        try:
            raw = await loop.run_in_executor(None, path.read_text, "utf-8")
        except OSError as err:
            raise ApiError(f"Could not read mock fixture {path}: {err}") from err

        try:
            data = json.loads(raw)
        except ValueError as err:
            raise ApiError(f"Mock fixture {path} is not valid JSON: {err}") from err

        status = 200
        if isinstance(data, dict) and "http_status" in data:
            data = dict(data)
            raw_status = data.pop("http_status")
            try:
                status = int(raw_status)
            except (TypeError, ValueError):
                raise ApiError(
                    f"Mock fixture {path} has a non-numeric http_status {raw_status!r}"
                ) from None

        _LOGGER.debug("Serving mocked response from %s (HTTP %s)", path, status)
        return status, data

    async def get_devices(self) -> list[DeviceDTO]:
        url = f"{self._base}/econtrol/modules"
        _LOGGER.debug("Fetching devices list: %s", url)

        _, data = await self._request(url, "get_devices")

        items = self._payload(data, "Devices request")
        if not isinstance(items, list):
            raise ApiError("Expected module list")
        devices = []
        for item in items:
            if (
                not isinstance(item, dict)
                or type(item.get("id")) is not int
                or not item.get("account_module_index")
                or not item.get("type")
            ):
                _LOGGER.warning("Skipping module without identity")
                continue
            devices.append(
                DeviceDTO(
                    item["id"],
                    item["account_module_index"],
                    item.get("name") or item["type"],
                    item["type"],
                )
            )
        return devices

    async def get_realtime_info(self, module_id: int) -> RealtimeInfoDTO:
        url = f"{self._base}/econtrol/modules/{module_id}/get_realtime_info"
        _LOGGER.debug("Fetching realtime info for %s: %s", module_id, url)

        _, data = await self._request(url, "get_realtime_info", module_id)

        return realtime(self._payload(data, "Realtime info request"))

    async def get_heatpump_heatloading_status(self, module_id: int) -> HeatLoadingDTO:
        url = f"{self._base}/econtrol/modules/{module_id}/heatloading_status"
        _LOGGER.debug("Fetching heatloading status for %s: %s", module_id, url)

        _, data = await self._request(url, "get_heatloading_status", module_id)

        payload = self._payload(data, "Heatloading request")
        if not isinstance(payload, dict) or "heatloading_active" not in payload:
            raise ApiError("Invalid heat loading data")
        configs = payload.get("configurations")
        return HeatLoadingDTO(
            boolean(payload["heatloading_active"]),
            {k: boolean(v) for k, v in configs.items()} if isinstance(configs, dict) else {},
        )

    async def get_zones(self, module_id: int) -> list[ZoneDTO]:
        """Fetch the regulation zones / control panels of a zone controller.

        See docs/zones-api.md for the supported controller types.
        """
        url = f"{self._base}/econtrol/modules/{module_id}/zones"
        _LOGGER.debug("Fetching zones for %s: %s", module_id, url)

        status, data = await self._request(url, "get_zones", module_id)

        if status == HTTP_NOT_ACCEPTABLE:
            if module_id not in self._not_a_zone_controller:
                self._not_a_zone_controller.add(module_id)
                _LOGGER.warning("Eplucon module %s does not expose zones", module_id)
            return []
        items = self._payload(data, "Zones request")
        if not isinstance(items, list):
            raise ApiError("Expected zone list")
        zones: list[ZoneDTO] = []
        for item in items:
            try:
                zones.append(self._parse_zone(item))
            except ValueError:
                _LOGGER.warning("Skipping zone without valid identity")

        _LOGGER.debug("Parsed %d zones for module %s", len(zones), module_id)
        return zones

    @staticmethod
    def _error_code(data: Any) -> int | None:
        """Return the response's error_code as an int, or None if unusable."""
        if not isinstance(data, dict):
            return None

        raw = data.get("error_code")
        if raw is None:
            return None

        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _parse_zone(item: dict) -> ZoneDTO:
        """Build a ZoneDTO from one /zones entry, enriching from raw_data.

        Raises ValueError for an entry that cannot be identified; anything the
        enrichment step can't make sense of is left as None rather than losing
        the top-level fields with it.
        """
        if not isinstance(item, dict):
            raise ValueError("Invalid zone")

        raw_id = item.get("id")
        if raw_id is None:
            raise ValueError("Missing zone ID")

        try:
            zone_id = int(raw_id)
        except (TypeError, ValueError):
            raise ValueError(f"zone entry has a non-numeric id {raw_id!r}: {item}") from None

        zone = ZoneDTO(
            id=zone_id,
            name=item.get("name"),
            mode=item.get("mode"),
            set_temperature=item.get("set_temperature"),
            current_temperature=item.get("current_temperature"),
        )

        raw = item.get("raw_data")
        if not raw:
            return zone

        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            _LOGGER.debug("Zone %s has unparseable raw_data", zone.id)
            return zone

        # Both keys can be present with a JSON null, so a `.get(key, {})`
        # default is not enough: check what actually came back.
        z = parsed.get("zone") if isinstance(parsed, dict) else None
        if not isinstance(z, dict):
            z = {}

        flags = z.get("flags")
        if not isinstance(flags, dict):
            flags = {}

        mode = parsed.get("mode") if isinstance(parsed, dict) else None
        if not isinstance(mode, dict):
            mode = {}
        if (
            "current_temperature" not in item
            and (value := number(z.get("currentTemperature"))) is not None
        ):
            zone.current_temperature = value / 10
        if (
            "set_temperature" not in item
            and (value := number(z.get("setTemperature", mode.get("setTemperature")))) is not None
        ):
            zone.set_temperature = value / 10
        if "mode" not in item:
            zone.mode = mode.get("mode")
        zone.humidity = z.get("humidity")
        zone.battery_level = z.get("batteryLevel")
        zone.signal_strength = z.get("signalStrength")
        zone.actuators_open = z.get("actuatorsOpen")
        zone.zone_state = z.get("zoneState")
        zone.relay_state = flags.get("relayState")
        zone.algorithm = flags.get("algorithm")

        return zone

    @staticmethod
    def _payload(data: Any, what: str, *, require_auth: bool = True) -> Any:
        if not isinstance(data, dict):
            raise ApiError(f"{what} returned invalid JSON")
        if data.get("auth") is False:
            raise ApiAuthError("Authentication failed")
        if require_auth and data.get("auth") is not True:
            raise ApiError(f"{what} missing auth")
        if "data" not in data:
            raise ApiError(f"{what} returned no data")
        return data["data"]

    async def _read(self, path, fixture, resource_id=None, **params):
        query = urlencode({key: value for key, value in params.items() if value is not None})
        url = f"{self._base}/{path}"
        if query:
            url += f"?{query}"
        _, body = await self._request(url, fixture, resource_id)
        return self._payload(body, fixture, require_auth=False)

    async def account_type(self) -> str:
        data = await self._read("account/info", "account")
        if not isinstance(data, dict) or data.get("account_type") not in (
            "customer",
            "dealer",
            "subdealer",
        ):
            raise ApiError("Invalid account type")
        return data["account_type"]

    async def customers(self):
        rows = _rows(await self._read("customer", "customers"))
        return [(row["id"], row.get("deb_nr")) for row in rows if type(row.get("id")) is int]

    async def get_connect_devices(self, customer_id=None):
        path = _customer_prefix(customer_id) + "devices"
        return _rows(await self._read(path, "connect_devices", customer_id))

    async def connect_statistics(
        self, kind, device_id, customer_id=None, *, view="last", start=None, end=None
    ):
        if not isinstance(kind, str) or not re.fullmatch("[a-z0-9_]+", kind):
            raise ValueError("Invalid Connect type")
        suffix = {"last": "/last", "summary": "", "detail": "/detail"}[view]
        path = f"{_customer_prefix(customer_id)}devices/{kind}/{_id(device_id)}/statistics{suffix}"
        data = await self._read(path, f"connect_{view}", device_id, **{"from": start, "to": end})
        if view == "last":
            if data is not None and not isinstance(data, dict):
                raise ApiError("Invalid latest reading")
            return data
        return _rows(data)

    async def module_history(self, module_id, period="day", month=None, year=None):
        if period not in ("day", "month", "year") or (month is None) != (year is None):
            raise ValueError("Select both month and year or neither")
        path = f"econtrol/modules/{_id(module_id)}/statistics"
        data = await self._read(
            path, "module_history", module_id, range=period, month=month, year=year
        )
        if data == []:
            return []
        if not isinstance(data, dict) or "data" not in data:
            raise ApiError("Invalid controller history")
        return [] if data["data"] is None else _rows(data["data"])

    async def monthly_energy(self, module_id, year, month=None):
        path = f"econtrol/modules/{_id(module_id)}/heatpump_energy_statistics"
        return _rows(
            await self._read(
                path,
                "monthly_energy",
                module_id,
                range="month" if month is not None else "year",
                month=month,
                year=year,
            )
        )

    async def get_solax_devices(self):
        return _rows(await self._read("solax", "solax_devices"))

    async def solax_latest(self, device_id):
        data = await self._read(f"solax/{_id(device_id)}/realtime_info", "solax_latest", device_id)
        if data is not None and not isinstance(data, dict):
            raise ApiError("Invalid Solax reading")
        return data

    async def solax_forecast(self, device_id):
        data = await self._read(
            f"solax/{_id(device_id)}/expected_energy_delivery", "solax_forecast", device_id
        )
        if not isinstance(data, dict) or str(data.get("unit")).lower() != "kwh":
            raise ApiError("Unexpected Solax forecast unit")
        return number(data.get("value"))

    async def solax_history(self, device_id, month=None, year=None):
        if (month is None) != (year is None):
            raise ValueError("Select both month and year or neither")
        return _rows(
            await self._read(
                f"solax/{_id(device_id)}/statistics",
                "solax_history",
                device_id,
                timeperiod="month" if month is not None else "prev-week",
                month=month,
                year=year,
            )
        )

    async def battery_report(self, device_id, date):
        return _rows(
            await self._read(
                f"solax/{_id(device_id)}/charge_discharge_report",
                "battery_report",
                device_id,
                date=date,
            )
        )

    async def weather(self, start, end, town=None):
        return _rows(
            await self._read(
                "weather/weather/get", "weather", date_from=start, date_till=end, town=town or None
            )
        )


def _id(value):
    if type(value) is not int or value <= 0:
        raise ValueError("Invalid resource ID")
    return value


def _customer_prefix(customer_id):
    return "" if customer_id is None else f"customer/{_id(customer_id)}/"


def _rows(data):
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ApiError("Expected a list of readings")
    return data
