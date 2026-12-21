import json

import pytest
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.eplucon.const import DOMAIN
from custom_components.eplucon.eplucon_api import limits
from custom_components.eplucon.eplucon_api.eplucon_client import EpluconApi
from custom_components.eplucon.eplucon_api.limits import ApiError, InstallationRejected
from custom_components.eplucon.eplucon_api.readings import boolean, number, realtime

from .test_stale_data import break_realtime_info, set_up
from .test_zones import FakeResponse, FakeSession, ok

FLAT = {
    "indoor_temp": 0,
    "outdoor_temp": None,
    "operation_mode": 2,
    "heating_mode": 3,
    "active_program": "defrost",
    "defrost_program_active": 1,
    "source_deltaT": 2.5,
    "dg1_status": False,
    "heat_program_active": 0,
    "future_field": "ignored",
}


def test_flat_aliases_and_nullable_fields():
    info = realtime(FLAT)
    assert info.flat
    assert info.common.indoor_temperature == 0
    assert info.common.outdoor_temperature is None
    assert info.common.dg1_status is False
    assert info.common.dg1 is None
    assert info.common.current_heating_state is False
    assert info.common.defrost_program_active is True


@pytest.mark.parametrize("value", [None, "", "nan", "inf", "unknown", {}])
def test_bad_values_are_not_zero_or_off(value):
    assert number(value) is None
    assert boolean(value) is None


async def test_throttle_is_shared_and_expires(monkeypatch):
    now = 500
    monkeypatch.setattr(limits, "monotonic", lambda: now)
    session = FakeSession(FakeResponse(429, headers={"Retry-After": "75"}), ok([]))
    api = EpluconApi("token", session=session)
    with pytest.raises(ApiError) as err:
        await api.get_realtime_info(1)
    assert err.value.retry_after == 75
    now += 74
    with pytest.raises(ApiError) as err:
        await api.get_devices()
    assert err.value.retry_after == 1
    assert session.calls == 1
    now += 1
    assert await api.get_devices() == []


async def test_unavailable_is_local_and_precedes_json_validation():
    session = FakeSession(FakeResponse(503, headers={"Retry-After": "90"}), ok(FLAT))
    api = EpluconApi("token", session=session)
    for _ in range(2):
        with pytest.raises(ApiError) as err:
            await api.get_realtime_info(1)
        assert err.value.status == 503
    assert (await api.get_realtime_info(2)).flat
    assert session.calls == 2


async def test_rejection_needs_explicit_message_and_no_header():
    api = EpluconApi(
        "token", session=FakeSession(FakeResponse(503, {"message": "Invalid account"}))
    )
    with pytest.raises(InstallationRejected):
        await api.get_realtime_info(1)


def test_zone_fallback_and_explicit_null():
    raw = json.dumps({"zone": {"currentTemperature": 215, "setTemperature": 205}})
    assert EpluconApi._parse_zone({"id": 1, "raw_data": raw}).current_temperature == 21.5
    zone = EpluconApi._parse_zone({"id": 1, "raw_data": raw, "current_temperature": None})
    assert zone.current_temperature is None
    assert zone.set_temperature == 20.5


async def test_dynamic_entities_and_registry_continuity(hass, fixture_dir):
    def update(**values):
        break_realtime_info(fixture_dir, {"auth": True, "data": {**FLAT, **values}})

    update()
    entry, coordinator = await set_up(hass)
    registry = er.async_get(hass)

    def entity(key, platform="sensor"):
        return registry.async_get_entity_id(platform, DOMAIN, f"1001337_{key}")

    assert hass.states.get(entity("indoor_temperature")).state == "0.0"
    assert hass.states.get(entity("operation_mode_text")).state == "Auto"
    assert hass.states.get(entity("heating_status")).state == "epex"
    assert hass.states.get(entity("defrost_program_active", "binary_sensor")).state == "on"
    assert entity("outdoor_temperature") is None
    update(outdoor_temp=10, defrost_program_active=None)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    outdoor = entity("outdoor_temperature")
    assert hass.states.get(outdoor).state == "10.0"
    assert hass.states.get(entity("defrost_program_active", "binary_sensor")).state == "unknown"
    registry.async_update_entity(outdoor, name="Garden")
    update()
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entity("outdoor_temperature") == outdoor
    assert registry.async_get(outdoor).name == "Garden"
    assert hass.states.get(outdoor).state == "unknown"


async def test_rejected_module_stops_until_reload(hass, fixture_dir):
    entry, coordinator = await set_up(hass)
    break_realtime_info(fixture_dir, {"http_status": 503, "message": "Invalid account"})
    await coordinator.async_refresh()
    assert coordinator.blocked == {1001337}
    issue = ir.async_get(hass)
    assert issue.async_get_issue(DOMAIN, "installation_1001337")
    break_realtime_info(fixture_dir, {"auth": True, "data": FLAT})
    await coordinator.async_refresh()
    assert coordinator.data[0].realtime_info is None
    assert coordinator.data[1].zones
    await hass.config_entries.async_reload(entry.entry_id)
    assert not issue.async_get_issue(DOMAIN, "installation_1001337")


async def test_reauth_preserves_entry(hass, fixture_dir):
    entry, _ = await set_up(hass)
    previous = dict(entry.data)
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_token": "replacement"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data == {**previous, "api_token": "replacement"}
    assert hass.config_entries.async_entries(DOMAIN) == [entry]


async def test_login_only_stores_token(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            "developer_options": {"use_mock_data": True},
            "login": {"username": "test", "password": "temporary-password", "exchange": True},
        },
    )
    await hass.async_block_till_done()
    assert result["data"]["api_token"] == "mock-api-token"
    assert "login" not in result["data"]
    assert "temporary-password" not in str(result["data"])


async def test_login_rejects_custom_endpoint():
    api = EpluconApi("", "https://example.test", use_mock_data=True)
    with pytest.raises(ApiError):
        await api.exchange_token("test", "temporary-password")


def test_config_schema_renders():
    from homeassistant.helpers.config_validation import custom_serializer
    from probatio import to_field_list

    from custom_components.eplucon.config_flow import build_schema

    assert to_field_list(build_schema(allow_login=True), custom_serializer=custom_serializer)


async def test_login_posts_once_without_bearer_and_reuses_token():
    class LoginSession:
        def post(self, url, **kwargs):
            assert url.endswith("/auth/login")
            assert kwargs["allow_redirects"] is False
            assert "Authorization" not in kwargs["headers"]
            assert kwargs["json"] == {"username": "test", "password": "one-off"}
            return FakeResponse(payload={"login": True, "access_token": "new"})

        def get(self, url, **kwargs):
            assert kwargs["headers"]["Authorization"] == "Bearer new"
            return ok([])

    api = EpluconApi("", session=LoginSession())
    assert await api.exchange_token("test", "one-off") == "new"
    assert await api.get_devices() == []


async def test_late_zone_and_empty_inventory(hass, fixture_dir):
    path = fixture_dir / "get_zones.json"
    initial = path.read_text()
    path.write_text(json.dumps({"auth": True, "data": []}))
    _, coordinator = await set_up(hass)
    registry = er.async_get(hass)
    uid = "1007331_zone_3221_zone_temperature"
    assert not registry.async_get_entity_id("sensor", DOMAIN, uid)
    path.write_text(initial)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    entity = registry.async_get_entity_id("sensor", DOMAIN, uid)
    assert hass.states.get(entity).state != "unavailable"
    path.write_text(json.dumps({"auth": True, "data": []}))
    await coordinator.async_refresh()
    assert hass.states.get(entity).state == "unavailable"


def test_flat_meter_and_demand_do_not_populate_legacy_outputs():
    info = realtime(
        {**FLAT, "energy_meter_power": -12, "import_energy": 34, "dg1": 1, "dg1_status": True}
    )
    assert info.common.total_active_power is None
    assert info.common.import_energy is None
    assert info.common.dg1 is None
    assert info.common.dg1_status is True
