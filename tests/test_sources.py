import json
from datetime import datetime, timezone

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.eplucon.const import DOMAIN
from custom_components.eplucon.eplucon_api.eplucon_client import EpluconApi
from custom_components.eplucon.sources import decode, metric

from .test_stale_data import set_up
from .test_zones import FakeSession, ok


@pytest.mark.parametrize(
    ("family", "key", "raw", "expected"),
    [
        ("thermostat", "temperature", 215, 21.5),
        ("thermostat", "humidity", 471, 47.1),
        ("thermostat", "dew_point", 0, False),
        ("heat_pump", "active_program", 6, "floor_drying"),
        ("heat_pump_supervisor", "annual_total_spf", 4.1, 4.1),
        ("heat_pump_cm_module", "outdoor_temp", 0, 0),
        ("heat_pump_e_source", "state", 2, "emergency"),
        ("e_net_controller", "mode", 0, "summer"),
        ("energy_meter", "ac_power", -123, -123),
        ("inverter", "bat_power_total", -7, -7),
        ("car_charger", "sockets_state", 3, "available"),
        ("ventilation", "room_air_co2", 410, 410),
        ("fancoil", "fan_running", 1, True),
        ("solax_charger", "charging_mode", 2, "eco"),
        ("solax_charger", "charger_status", 99, None),
    ],
)
def test_connect_units(family, key, raw, expected):
    assert decode(family, key, metric(family, key), raw) == expected


async def test_reports_and_source_entities(hass, fixture_dir, monkeypatch):
    from custom_components.eplucon import sources

    monkeypatch.setattr(
        sources.dt_util, "utcnow", lambda: datetime(2026, 12, 1, 9, 10, tzinfo=timezone.utc)
    )
    entry, coordinator = await set_up(
        hass, sources={"connect": True, "solax": True, "weather": True, "monthly_energy": True}
    )

    def state(uid, platform="sensor"):
        entity = er.async_get(hass).async_get_entity_id(platform, DOMAIN, uid)
        return hass.states.get(entity).state

    assert state("connect_own_thermostat_13_temperature") == "21.4"
    assert state("connect_own_thermostat_13_is_window_open", "binary_sensor") == "off"
    assert state("weather_temperature") == "5.2"
    assert coordinator.sources.samples["monthly_1001337"][2]["period"] == "2026-11"
    assert coordinator.sources.samples["monthly_1001337"][2]["delivered_heat"] == 415
    assert state("solax_12_tomorrow_yield") == "12.5"

    async def report(name, **kwargs):
        return await hass.services.async_call(
            DOMAIN,
            "get_report",
            {"report": name, "config_entry_id": entry.entry_id, **kwargs},
            blocking=True,
            return_response=True,
        )

    data = await report("monthly_energy", resource_id=1001337, year=2026)
    assert data["rows"][0]["delivered_heat"] == 415
    assert (await report("module_history", resource_id=1001337))["rows"]
    for view in ("connect_summary", "connect_detail"):
        assert await report(view, resource_id=13, device_type="thermostat") == {"rows": []}
    assert (await report("battery_report", resource_id=12, start="2026-12-01"))["rows"]
    assert (await report("weather", start="2026-12-01", end="2026-12-02"))["rows"]
    assert await report("solax_history", resource_id=12) == {"rows": []}
    with pytest.raises(ServiceValidationError):
        await report("module_history", resource_id=12)
    with pytest.raises(ServiceValidationError):
        await report("monthly_energy", resource_id=1001337)
    with pytest.raises(ServiceValidationError):
        await report("weather", start="2026-01-01", end="2026-12-01")


async def test_dealer_scoping():
    session = FakeSession(ok([]), ok(None), ok([]), ok([]))
    api = EpluconApi("token", session=session)
    urls = []
    get = session.get

    def capture(url, **kwargs):
        urls.append(url)
        return get(url, **kwargs)

    session.get = capture
    await api.get_connect_devices(42)
    for view in ("last", "summary", "detail"):
        await api.connect_statistics("thermostat", 13, customer_id=42, view=view)
    assert all("/customer/42/devices" in url for url in urls)
    assert urls[-1].endswith("/statistics/detail")
    with pytest.raises(ValueError):
        await api.connect_statistics("../", 13)


async def test_connect_only_entry(hass, fixture_dir):
    (fixture_dir / "get_devices.json").write_text(json.dumps({"auth": True, "data": []}))
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"],
        {
            "api_token": "mock",
            "developer_options": {"use_mock_data": True},
            "sources": {"connect": True},
        },
    )
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    assert result["result"].runtime_data.sources.connect_ids == {("thermostat", 13)}


async def test_dealer_flow_selects_only_one_customer(hass):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "api_token": "mock",
            "developer_options": {"use_mock_data": True},
            "sources": {"connect": True, "customer_id": 42, "connect_ids": "13, 13"},
        },
    )
    await hass.async_block_till_done()
    assert result["data"]["devices"] == []
    assert result["data"]["sources"]["connect_ids"] == [13]
    assert set(result["result"].runtime_data.sources.samples) == {"connect_42_thermostat_13"}


@pytest.mark.parametrize(
    ("family", "key"),
    [
        ("heat_pump", "annual_efficiency"),
        ("heat_pump", "instant_unknown"),
        ("solax_charger", "charging_power"),
        ("solax_charger", "charge_energy"),
        ("inverter", "pv_unknown_total"),
    ],
)
def test_unspecified_metrics_do_not_inherit_energy_units(family, key):
    assert metric(family, key) is None
