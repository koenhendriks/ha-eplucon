import logging
from typing import Any, Callable, Dict, Optional

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult, section
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_API_ENDPOINT,
    CONF_API_TOKEN,
    CONF_DEVELOPER_OPTIONS,
    CONF_USE_MOCK_DATA,
    CONF_WEB_CONTROL,
    CONF_WEB_PASSWORD,
    CONF_WEB_TWO_FACTOR,
    CONF_WEB_USERNAME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EPLUCON_API_TOKENS_URL,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
    SUPPORTED_TYPES,
)
from .coordinator import budget_for
from .eplucon_api.DTO.DeviceDTO import stored_device
from .eplucon_api.eplucon_client import BASE_URL, ApiAuthError, ApiError, EpluconApi
from .eplucon_api.web_control import (
    EpluconWebControl,
    WebControlAuthError,
    WebControlError,
    WebControlTwoFactorInvalid,
    WebControlTwoFactorRequired,
    is_totp_secret,
    portal_url_from_api,
)
from .web_coordinator import session_store

_LOGGER = logging.getLogger(__name__)


def selected_ids(value):
    if not value.strip():
        return []
    parts = [part.strip() for part in value.split(",")]
    if not all(part.isdecimal() and int(part) > 0 for part in parts):
        raise ApiError("Invalid device selection", 422)
    return sorted({int(part) for part in parts})


def parse_sources(raw):
    sources = dict(raw)
    for key in ("connect_ids", "solax_ids"):
        if isinstance(sources.get(key), str):
            sources[key] = selected_ids(sources[key])
    return sources


def build_schema(
    api_token: Optional[str] = None,
    api_endpoint: str = BASE_URL,
    use_mock_data: bool = False,
    scan_interval: int = DEFAULT_SCAN_INTERVAL,
    web_control: Optional[Dict[str, str]] = None,
    sources=None,
    allow_login=False,
) -> vol.Schema:
    """Build the form schema shared by the setup step and the options step.

    The mock switch sits in its own collapsed "Developer tools" section rather
    than being a magic API endpoint: a fake host still has to resolve in DNS,
    so it could never be reached. The section is shown expanded once mock data
    is on, so it can't be left enabled unnoticed.

    Web control is optional but shown open, so it gets noticed; developer
    tools stay last. The web control fields use suggested values rather than
    defaults so they can be emptied to turn web control off again.
    """
    web_control = web_control or {}
    sources = sources or {}

    def suggested(key: str) -> dict:
        value = web_control.get(key)
        return {"suggested_value": value} if value else {}

    api_token_key = (
        vol.Required(CONF_API_TOKEN)
        if api_token is None
        else vol.Required(CONF_API_TOKEN, default=api_token)
    )

    credentials = {api_token_key: TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
    if allow_login:
        credentials = {
            vol.Optional(CONF_API_TOKEN): TextSelector(
                TextSelectorConfig(type=TextSelectorType.PASSWORD)
            ),
            vol.Optional("login"): section(
                vol.Schema(
                    {
                        vol.Optional("username"): str,
                        vol.Optional("password"): TextSelector(
                            TextSelectorConfig(type=TextSelectorType.PASSWORD)
                        ),
                        vol.Optional("exchange", default=False): bool,
                    }
                ),
                {"collapsed": True},
            ),
        }

    return vol.Schema(
        {
            **credentials,
            vol.Required(CONF_API_ENDPOINT, default=api_endpoint): str,
            vol.Required(CONF_SCAN_INTERVAL, default=scan_interval): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL)
            ),
            vol.Optional("sources"): section(
                vol.Schema(
                    {
                        vol.Optional("connect", default=sources.get("connect", False)): bool,
                        vol.Optional("solax", default=sources.get("solax", False)): bool,
                        vol.Optional(
                            "monthly_energy", default=sources.get("monthly_energy", False)
                        ): bool,
                        vol.Optional(
                            "connect_ids",
                            description={
                                "suggested_value": ",".join(
                                    map(str, sources.get("connect_ids", []))
                                )
                            },
                        ): str,
                        vol.Optional(
                            "solax_ids",
                            description={
                                "suggested_value": ",".join(map(str, sources.get("solax_ids", [])))
                            },
                        ): str,
                        vol.Optional("weather", default=sources.get("weather", False)): bool,
                        vol.Optional(
                            "town", description={"suggested_value": sources.get("town", "")}
                        ): str,
                        vol.Optional(
                            "customer_id",
                            description={"suggested_value": sources.get("customer_id")},
                        ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                    }
                ),
                {"collapsed": not any(sources.values())},
            ),
            vol.Optional(CONF_WEB_CONTROL): section(
                vol.Schema(
                    {
                        vol.Optional(
                            CONF_WEB_USERNAME, description=suggested(CONF_WEB_USERNAME)
                        ): TextSelector(
                            TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
                        ),
                        vol.Optional(
                            CONF_WEB_PASSWORD, description=suggested(CONF_WEB_PASSWORD)
                        ): TextSelector(
                            TextSelectorConfig(
                                type=TextSelectorType.PASSWORD, autocomplete="current-password"
                            )
                        ),
                        vol.Optional(
                            CONF_WEB_TWO_FACTOR, description=suggested(CONF_WEB_TWO_FACTOR)
                        ): TextSelector(
                            TextSelectorConfig(
                                type=TextSelectorType.PASSWORD, autocomplete="one-time-code"
                            )
                        ),
                    }
                ),
                {"collapsed": False},
            ),
            vol.Required(CONF_DEVELOPER_OPTIONS): section(
                vol.Schema(
                    {
                        vol.Required(CONF_USE_MOCK_DATA, default=use_mock_data): bool,
                    }
                ),
                {"collapsed": not use_mock_data},
            ),
        }
    )


def read_use_mock_data(user_input: Dict[str, Any]) -> bool:
    """Read the mock switch out of the developer options section."""
    developer_options = user_input.get(CONF_DEVELOPER_OPTIONS) or {}
    return bool(developer_options.get(CONF_USE_MOCK_DATA, False))


def read_web_control(user_input: Dict[str, Any]) -> Dict[str, str]:
    """Read the web control section; empty fields come back as ''."""
    web = user_input.get(CONF_WEB_CONTROL) or {}
    return {
        key: (web.get(key) or "").strip()
        for key in (CONF_WEB_USERNAME, CONF_WEB_PASSWORD, CONF_WEB_TWO_FACTOR)
    }


def stored_web_control(entry_data: Dict[str, Any]) -> Dict[str, str]:
    return {
        key: entry_data.get(key) or ""
        for key in (CONF_WEB_USERNAME, CONF_WEB_PASSWORD, CONF_WEB_TWO_FACTOR)
    }


async def async_validate_web_control(
    hass: HomeAssistant,
    web: Dict[str, str],
    api_endpoint: str,
    use_mock_data: bool,
    stored: Optional[Dict[str, str]] = None,
) -> tuple[Dict[str, Optional[str]], Optional[str]]:
    """Check the web control login. Returns entry data to store, or an error key.

    A one-time 2FA code is used for this login and then dropped; only an
    authenticator key is kept. Saving the options again without a new code
    keeps the existing portal session instead of logging in again.
    """
    username = web[CONF_WEB_USERNAME]
    password = web[CONF_WEB_PASSWORD]
    two_factor = web[CONF_WEB_TWO_FACTOR]

    if not username and not password:
        return {CONF_WEB_USERNAME: None, CONF_WEB_PASSWORD: None, CONF_WEB_TWO_FACTOR: None}, None
    if not username or not password:
        return {}, "web_credentials_incomplete"

    key = two_factor if is_totp_secret(two_factor) else None
    data = {CONF_WEB_USERNAME: username, CONF_WEB_PASSWORD: password, CONF_WEB_TWO_FACTOR: key}

    stored = stored or {}
    unchanged = (
        username == stored.get(CONF_WEB_USERNAME)
        and password == stored.get(CONF_WEB_PASSWORD)
        and two_factor in ("", stored.get(CONF_WEB_TWO_FACTOR) or "")
    )
    if use_mock_data or unchanged:
        if unchanged:
            data[CONF_WEB_TWO_FACTOR] = stored.get(CONF_WEB_TWO_FACTOR) or None
        return data, None

    # Only for this login test. Home Assistant's own sessions are detached,
    # not closed: they share its connection pool.
    session = aiohttp_client.async_create_clientsession(
        hass, auto_cleanup=False, cookie_jar=aiohttp.CookieJar()
    )
    client = EpluconWebControl(
        portal_url_from_api(api_endpoint),
        username,
        password,
        session,
        two_factor=two_factor,
    )
    try:
        await client.async_login()
    except WebControlTwoFactorRequired:
        return {}, "web_two_factor_required"
    except WebControlTwoFactorInvalid:
        return {}, "web_two_factor_invalid"
    except WebControlAuthError:
        return {}, "web_auth"
    except (WebControlError, aiohttp.ClientError, TimeoutError):
        _LOGGER.info("Could not reach the Eplucon portal for web control", exc_info=True)
        return {}, "web_connect"
    finally:
        cookies = client.session_cookies()
        session.detach()

    await session_store(hass).async_save({"username": username, "cookies": cookies})
    return data, None


def supported_devices(devices: list, log: Callable[..., None]) -> list[dict]:
    """Return the supported modules in the shape they are stored in the entry."""
    supported = []
    for device in devices:
        if device.type in SUPPORTED_TYPES:
            supported.append(stored_device(device))
        else:
            log(
                "Device %s with type %s is not supported yet. Skipping...",
                device.name,
                device.type,
            )
    return supported


async def validate_inventory(client, sources):
    customer = sources.get("customer_id")
    if customer:
        if not sources.get("connect") or sources.get("solax"):
            raise ApiError("Dealer accounts require Connect only")
        if await client.account_type() not in ("dealer", "subdealer"):
            raise ApiError("Dealer token required")
        if customer not in {identifier for identifier, _ in await client.customers()}:
            raise ApiError("Unknown dealer customer")
    modules = [] if customer else await client.get_devices()
    extra = False
    if sources.get("connect"):
        available = {d.get("id") for d in await client.get_connect_devices(customer)}
        if not set(sources.get("connect_ids", [])) <= available:
            raise ApiError("Unknown Connect ID", 422)
        extra = bool(available)
    if sources.get("solax"):
        available = {d.get("id") for d in await client.get_solax_devices()}
        if not set(sources.get("solax_ids", [])) <= available:
            raise ApiError("Unknown Solax ID", 422)
        extra = bool(available) or extra
    if sources.get("weather"):
        from homeassistant.util import dt as dt_util

        today = dt_util.now().date()
        await client.weather(today, today, sources.get("town"))
        extra = True
    return modules, extra


class EpluconConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Eplucon."""

    VERSION = 1

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        errors = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            endpoint = entry.data.get(CONF_API_ENDPOINT, BASE_URL)
            mock = entry.data.get(CONF_USE_MOCK_DATA, False)
            client = EpluconApi(
                user_input[CONF_API_TOKEN],
                endpoint,
                aiohttp_client.async_get_clientsession(self.hass),
                use_mock_data=mock,
                budget=budget_for(self.hass, endpoint, mock),
            )
            try:
                devices, extra = await validate_inventory(client, entry.data.get("sources", {}))
                old = {d["account_module_index"] for d in entry.data["devices"]}
                if (
                    (not old and not extra)
                    or old
                    and not old.intersection(d.account_module_index for d in devices)
                ):
                    errors["base"] = "wrong_account"
                else:
                    return self.async_update_reload_and_abort(entry, data_updates=user_input)
            except ApiAuthError:
                errors["base"] = "auth"
            except (ApiError, aiohttp.ClientError, TimeoutError):
                errors["base"] = "api"
        return self.async_show_form(
            step_id="reauth_confirm",
            errors=errors,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_API_TOKEN): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
        )

    async def async_step_user(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        """Handle the initial step."""
        errors: Dict[str, str] = {}
        api_token: Optional[str] = None
        api_endpoint: str = BASE_URL
        use_mock_data = False
        scan_interval = DEFAULT_SCAN_INTERVAL
        web: Dict[str, str] = {}
        sources = {}

        _LOGGER.debug("Starting Eplucon config flow")

        if user_input is not None:
            # Attempt to connect to the API using the provided API token & endpoint
            api_token = user_input.get(CONF_API_TOKEN, "").strip()
            api_endpoint = user_input[CONF_API_ENDPOINT]
            scan_interval = user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            use_mock_data = read_use_mock_data(user_input)
            web = read_web_control(user_input)
            client = EpluconApi(
                api_token,
                api_endpoint,
                aiohttp_client.async_get_clientsession(self.hass),
                use_mock_data=use_mock_data,
                budget=budget_for(self.hass, api_endpoint, use_mock_data),
            )

            try:
                sources = parse_sources(user_input.get("sources", sources))
                login = user_input.get("login") or {}
                if login.get("exchange"):
                    if api_token or not login.get("username") or not login.get("password"):
                        raise ApiError("Choose exactly one sign-in method", 422)
                    api_token = await client.exchange_token(login["username"], login["password"])
                if not api_token:
                    raise ApiAuthError("Missing token")
                fetched, extra = await validate_inventory(client, sources)

                devices = supported_devices(fetched, _LOGGER.warning)

                if not devices and not extra:
                    errors["base"] = "no-devices"
                else:
                    web_data, web_error = await async_validate_web_control(
                        self.hass, web, api_endpoint, use_mock_data
                    )
                    if web_error:
                        errors["base"] = web_error
                    else:
                        return self.async_create_entry(
                            title="Eplucon",
                            data={
                                "devices": devices,
                                "sources": sources,
                                CONF_API_TOKEN: api_token,
                                CONF_API_ENDPOINT: api_endpoint,
                                CONF_SCAN_INTERVAL: scan_interval,
                                CONF_USE_MOCK_DATA: use_mock_data,
                                **web_data,
                            },
                        )

            except ApiAuthError:
                # Handle authentication error
                _LOGGER.info("Authentication failed with the provided API token")
                errors["base"] = "auth"

            except ApiError as err:
                _LOGGER.info("Failed to fetch devices from Eplucon API")
                errors["base"] = {403: "denied", 429: "rate_limit", 422: "invalid_input"}.get(
                    err.status, "api"
                )

            except (aiohttp.ClientError, TimeoutError):
                errors["base"] = "unknown"

        # If the user input is not valid or an error occurred, show the form again with the error message
        return self.async_show_form(
            step_id="user",
            data_schema=build_schema(
                api_token,
                api_endpoint,
                use_mock_data,
                scan_interval,
                web,
                sources,
                allow_login=True,
            ),
            errors=errors,
            description_placeholders={"api_tokens_url": EPLUCON_API_TOKENS_URL},
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get the options flow for this handler."""
        return EpluconOptionsFlowHandler(config_entry)


class EpluconOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle Eplucon options."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize Eplucon options flow."""
        super().__init__()
        self._config_entry = config_entry

    async def async_step_init(self, user_input: Optional[Dict[str, Any]] = None) -> FlowResult:
        """Manage the options for the integration."""
        errors: Dict[str, str] = {}
        entry_data = self._config_entry.data
        api_token = entry_data.get(CONF_API_TOKEN)
        api_endpoint = entry_data.get(CONF_API_ENDPOINT, BASE_URL)
        use_mock_data = entry_data.get(CONF_USE_MOCK_DATA, False)
        scan_interval = entry_data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        stored_web = stored_web_control(entry_data)
        web = stored_web
        sources = entry_data.get("sources", {})

        if user_input is not None:
            # If the user has provided new data, update the config entry
            api_token = user_input.get(CONF_API_TOKEN)
            api_endpoint = user_input.get(CONF_API_ENDPOINT, BASE_URL)
            scan_interval = user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            use_mock_data = read_use_mock_data(user_input)
            web = read_web_control(user_input)

            # Revalidate the API token to ensure it's correct
            client = EpluconApi(
                api_token,
                api_endpoint,
                aiohttp_client.async_get_clientsession(self.hass),
                use_mock_data=use_mock_data,
                budget=budget_for(self.hass, api_endpoint, use_mock_data),
            )

            try:
                sources = parse_sources(user_input.get("sources", sources))
                fetched, extra = await validate_inventory(client, sources)

                devices = supported_devices(fetched, _LOGGER.debug)

                web_data, web_error = (
                    await async_validate_web_control(
                        self.hass, web, api_endpoint, use_mock_data, stored_web
                    )
                    if devices or extra
                    else ({}, None)
                )

                if not devices and not extra:
                    errors["base"] = "no-devices"
                elif web_error:
                    errors["base"] = web_error
                else:
                    # Update the configuration entry with the new API token and devices.
                    # Keep the rest of the entry data: dropping the endpoint or the
                    # mock switch here would silently reset them on every save.
                    self.hass.config_entries.async_update_entry(
                        self._config_entry,
                        data={
                            **entry_data,
                            CONF_API_TOKEN: api_token,
                            CONF_API_ENDPOINT: api_endpoint,
                            CONF_SCAN_INTERVAL: scan_interval,
                            CONF_USE_MOCK_DATA: use_mock_data,
                            "devices": devices,
                            "sources": sources,
                            **web_data,
                        },
                    )
                    return self.async_create_entry(title="", data={})

            except ApiAuthError:
                # Handle authentication error
                _LOGGER.info("Authentication failed with the provided API token")
                errors["base"] = "auth"

            except ApiError as err:
                _LOGGER.info("Failed to fetch devices from Eplucon API")
                errors["base"] = {403: "denied", 429: "rate_limit", 422: "invalid_input"}.get(
                    err.status, "api"
                )

            except (aiohttp.ClientError, TimeoutError):
                errors["base"] = "unknown"

        # Show the options form with the current API token as the default value
        return self.async_show_form(
            step_id="init",
            data_schema=build_schema(
                api_token, api_endpoint, use_mock_data, scan_interval, web, sources
            ),
            errors=errors,
        )
