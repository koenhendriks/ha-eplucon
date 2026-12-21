# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [2.2.0](https://github.com/koenhendriks/ha-eplucon/releases/2.2.0) - 2026-12-21

This release adds support for TH-Touch 2.0 and fixes room temperature changes on heat pumps that use a different control in the Eplucon portal. **Your existing settings, entity IDs and custom names are preserved.** The new data sources are off by default.

### Added
* ([#55](https://github.com/koenhendriks/ha-eplucon/pull/55)) Home Assistant now detects both generations of heat pump controllers. On TH-Touch 2.0 you can see which program is running, when the heat pump is defrosting and which groups are asking for heating or cooling. New zone diagnostics flag lost communication and faulty sensors.
* ([#55](https://github.com/koenhendriks/ha-eplucon/pull/55)) Under **Configure > Optional data sources**, you can add Eplucon Connect devices, Solax readings and tomorrow's solar forecast, or the hourly outdoor temperature for your town. You can also enable sensors for last month's electricity use, heat and cooling. The new `eplucon.get_report` action lets automations request historical readings.
* ([#55](https://github.com/koenhendriks/ha-eplucon/pull/55)) You can now request an API token with your portal login during setup. If your token stops working, Home Assistant prompts you to replace it without removing the integration.

### Changed
* ([#55](https://github.com/koenhendriks/ha-eplucon/pull/55)) New installations check heat pump readings every 60 seconds. Existing installations keep their configured interval. Zone readings follow the portal's 15-minute refresh cycle.

### Fixed
* ([#56](https://github.com/koenhendriks/ha-eplucon/pull/56)) On some heat pumps, changing the room temperature in Home Assistant appeared to work but left the target unchanged in the portal. The thermostat and target temperature number now use the room control shown on each heat pump's dashboard. Thanks to [@sytsehub](https://github.com/sytsehub) for the working example in [#49](https://github.com/koenhendriks/ha-eplucon/issues/49).
* ([#53](https://github.com/koenhendriks/ha-eplucon/pull/53)) A zone's **Call for Heat** sensor now shows *unknown* when the portal leaves out the relay state. This prevents automations from treating missing data as a signal that heating has stopped. By [@OpenDeernet](https://github.com/OpenDeernet)
* ([#55](https://github.com/koenhendriks/ha-eplucon/pull/55)) A real zero stays zero, and missing readings show as *unknown*. Sensors and zones that first report after startup now appear without a reload. If one module or reading fails, the others keep updating. The integration also respects the portal's waiting time before retrying.

Thanks to [@koenhendriks](https://github.com/koenhendriks) for the API update, the room temperature fix and the [test dependency fix](https://github.com/koenhendriks/ha-eplucon/pull/54).

## [2.1.3](https://github.com/koenhendriks/ha-eplucon/releases/2.1.3) - 2026-12-17

### Fixed
* ([#52](https://github.com/koenhendriks/ha-eplucon/pull/52)) The integration now discovers and polls zone controllers that the API reports as `zones_controller`, alongside `zones_system_controller`. If your zones were missing, reload the integration after updating to pick up the controller and its zone entities.

## [2.1.2](https://github.com/koenhendriks/ha-eplucon/releases/2.1.2) - 2026-11-20

### Fixed
* The config entry no longer stores the API data of the moment the integration was set up or its options were saved. Only each module's id, name and type are kept; the realtime values and zones that were stored with them are removed at the next start. That stored data was what made setup fail in [#50](https://github.com/koenhendriks/ha-eplucon/pull/50), and after a restart it could also show up as current values: when the first refresh returned no valid data, the sensors showed the temperatures and operating hours from the last time the options were saved. They now stay unknown until the API answers with valid data. Stored modules are type checked again, as before 2.1.1. Zone controllers no longer fall back on zones stored in the entry, so if the first zone request after a start comes back empty, the zone entities only appear after the integration is reloaded.
* When the module list had two unsupported modules in a row, the setup and options dialogs kept the second one.

## [2.1.1](https://github.com/koenhendriks/ha-eplucon/releases/2.1.1) - 2026-11-20

### Fixed
* ([#50](https://github.com/koenhendriks/ha-eplucon/pull/50)) After a Home Assistant restart the integration could fail to set up with `dacite.exceptions.WrongTypeError: wrong value type for field "realtime_info.common.operation_mode" - should be "int" instead of value "None"`, and it never recovered on its own. Saving the options stores the module list in the config entry together with the realtime values of that moment, and the API sometimes sends `operation_mode: null`. The stored modules are now loaded without type checks, the same way the refresh already reads the API data, so a stored `null` no longer blocks setup. By [@christianvaes](https://github.com/christianvaes)

## [2.1.0](https://github.com/koenhendriks/ha-eplucon/releases/2.1.0) - 2026-11-13

Big thanks to [@knz](https://github.com/knz) for this release.

### Added
* ([#45](https://github.com/koenhendriks/ha-eplucon/pull/45)) With web control on, every zone of a zone controller (th-TOUCH) gets a **thermostat** (climate) entity on its zone device, so a room's target temperature can be set from Home Assistant. Related to ([#28](https://github.com/koenhendriks/ha-eplucon/issues/28)). It shows the zone's temperature, humidity, heating or cooling and call for heat from the API, and sets the target (5-35 °C, in steps of 0.1 °C) through the portal's *Constante temperatuur* dialog, which puts the zone on a constant temperature. **Setting a target turns off the zone's schedule**; pick the schedule again on the portal or the control panel. The zone setpoints are read from the portal's zones page with the other web control settings every 5 minutes, which also keeps the portal session alive on accounts with zones but no heat pump. If the portal can't be read, the zone thermostats keep showing the readings from the API and only setting a target is refused. After a zone write the API is refreshed too, so the new target doesn't wait for a long update interval. See `docs/zones-api.md`. By [@knz](https://github.com/knz)

## [2.0.0](https://github.com/koenhendriks/ha-eplucon/releases/2.0.0) - 2026-11-12

### Added
* Optional **web control**: change heat pump settings from Home Assistant through the Eplucon portal website, which the official API can't do. Add your portal e-mail address and password (and, for accounts with 2-step authentication, the current code or the authenticator key) in the new **Web control (optional)** section of the setup or options dialog. Each heat pump then gets a thermostat (climate) entity plus number, switch and select entities for the target room temperature, warm water temperature and restart delta, heating and cooling thresholds, heating, cooling and warm water on/off, heat pump state, operation mode and heating curve correction. Settings are read from the portal every 5 minutes; a lost login or 2FA session shows up as a repair notice and never affects the read-only sensors. Based on the requests worked out by [@pdevick](https://github.com/pdevick) in [pdevick/EpluControl](https://github.com/pdevick/EpluControl); see `docs/web-control.md`.

  The thermostat, with the room temperature from the API and the target set through the portal:

  ![Thermostat dialog](docs/images/web-control-thermostat.png)

  Operation mode, heat pump state and heating curve correction offer the same choices as the portal:

  ![Operation mode choices](docs/images/web-control-operation-mode.png)

  The new section in the setup and options dialog, open by default:

  ![Web control section in the Eplucon options dialog](docs/images/web-control-options.png)

  The heat pump's new controls, with the values read from the portal:

  ![Controls of the heat pump device](docs/images/web-control-device.png)

### Changed
* The **Developer tools** section is now the last one in the setup and options dialog.

## [1.7.0](https://github.com/koenhendriks/ha-eplucon/releases/1.7.0) - 2026-10-21

### Added
* ([#41](https://github.com/koenhendriks/ha-eplucon/issues/41)) An **Update interval (seconds)** setting in the setup and options dialog, from 30 seconds (the default, as before) up to an hour. Saving the options now reloads the integration, so a new interval, API token or endpoint takes effect right away instead of after a restart.

### Fixed
* ([#41](https://github.com/koenhendriks/ha-eplucon/issues/41)) Since October 2026 the portal answers `Invalid account` (error_code 400) for minutes at a time, several times a day, on accounts that are fine. Every such answer made all sensors unavailable, leaving gaps in the history and triggering automations. Portal errors, connection errors and timeouts now keep the last known values for up to 30 minutes; only when the portal keeps failing past that do the entities go unavailable. The start of an outage is logged once as a warning and the recovery as info. Connection errors and timeouts are also no longer logged as `Unexpected error while updating Eplucon data` with a stacktrace. An authentication failure still makes the entities unavailable straight away. Thanks for reporting, Maarten!

## [1.6.3](https://github.com/koenhendriks/ha-eplucon/releases/1.6.3) - 2026-10-20

### Added
* ([#40](https://github.com/koenhendriks/ha-eplucon/pull/40)) Brand assets (icon and logo) shipped with the integration in `custom_components/eplucon/brand/`, so Home Assistant 2026.3 and newer show the Eplucon branding from the integration itself. Thanks [@frenck](https://github.com/frenck)!

### Fixed
* Hassfest validation failed because `aiohttp` was listed in the manifest requirements. Home Assistant already ships aiohttp, so the requirement is removed.

## [1.6.2](https://github.com/koenhendriks/ha-eplucon/releases/1.6.2) - 2026-09-12

### Fixed
* ([#39](https://github.com/koenhendriks/ha-eplucon/pull/39)) The integration failed to set up, and every refresh logged `Unexpected error while updating Eplucon data` with a `KeyError: 'data'` stacktrace, when the portal answered a module request with an error body such as `{"auth": true, "message": "Invalid account", "error_code": 400}`. The realtime, heatloading and module list endpoints read the response as if it were a success and tripped over the missing `data` member. The client now checks the HTTP status, `error_code` and the presence of `data` on every endpoint, the same way the zones endpoint already did, and reports the portal's own message (`Realtime info request for module 1003151 returned error_code 400: Invalid account`). The coordinator raises `UpdateFailed` for API errors, so entities become unavailable and Home Assistant logs the failure once, and its recovery, instead of a stacktrace on every refresh.

## [1.6.1](https://github.com/koenhendriks/ha-eplucon/releases/1.6.1) - 2026-08-20

### Added
* A **Use mock data** switch under **Developer tools** in the setup and options dialog. With it on, all data comes from the JSON fixtures in `custom_components/eplucon/eplucon_api/mock/` — a mock heat pump and a mock zone controller with five zones — so the integration can be run and developed without a real installation or an API token. No request is sent and the API endpoint is left untouched. Fixtures are re-read on every refresh, can be overridden per module (`get_zones.1007331.json`), and can mock an error response with an `http_status` key. See the "Mock data" section in the README.

### Changed
* All API requests now go through one request helper. A response whose content type isn't JSON is reported as an API error, the same as an unparseable body, instead of raising an aiohttp `ContentTypeError` past the config flow's error handling.

### Removed
* `eplucon_api/eplucon_client_mock.py`, a copy of the client that had drifted behind the real one and could only be used by editing an import. The **Use mock data** switch replaces it.

### Fixed
* A custom API endpoint was reset to the default the next time the integration options were saved. Saving the options wrote back only the API token and the device list, so every other field in the config entry was dropped; the options step now keeps them. Reported by a user running a custom endpoint.   

Thanks for reporting, Markus!

* Config entries pointing at `https://mock.test`, the short-lived way of selecting mock data, are migrated at startup to the default endpoint with the **Use mock data** switch turned on, instead of failing to resolve that host.

## [1.6.0](https://github.com/koenhendriks/ha-eplucon/releases/1.6.0) - 2026-08-12

Big thanks to [@knz](https://github.com/knz) for this release.

### Added
* ([#36](https://github.com/koenhendriks/ha-eplucon/pull/36)) Support for `zones_system_controller` modules (th-TOUCH). Each regulation zone / control panel is exposed as its own Home Assistant device with read-only sensors: current temperature, target temperature, humidity, battery, signal strength, mode and regulation direction, plus a "Call for Heat" binary sensor. Zone entities are named after their zone (`sensor.woonkamer_temperature`), and become unavailable when the zone drops out of the API rather than reporting a stale value. Related to ([#28](https://github.com/koenhendriks/ha-eplucon/issues/28)), though note the target temperature still cannot be changed from Home Assistant, because the public API does not expose a way to set it. By [@knz](https://github.com/knz)
* ([#36](https://github.com/koenhendriks/ha-eplucon/pull/36)) Documentation of the zones API in `docs/zones-api.md` by [@knz](https://github.com/knz)
* ([#36](https://github.com/koenhendriks/ha-eplucon/pull/36)) Tests for the zones endpoint: `raw_data` parsing, the documented HTTP 406 path, and zone entity naming and availability by [@knz](https://github.com/knz)
* pytest now runs in CI, so the test suite gates pushes and pull requests alongside the existing HACS and hassfest validation.

### Fixed
* Hassfest validation failed because the config flow description had the API token URL written inline in `strings.json`. The URL is now supplied as a `description_placeholders` value, which is what hassfest asks for. The text shown when setting up the integration is unchanged.

## [1.5.1](https://github.com/koenhendriks/ha-eplucon/releases/1.5.1) - 2026-01-27

### Fixed
* ([#31](https://github.com/koenhendriks/ha-eplucon/pull/31)) Changed import_energy and export_energy types to Union to handle both int and float values by [@joopmartens](https://github.com/joopmartens)

## [1.5.0](https://github.com/koenhendriks/ha-eplucon/releases/1.5.0) - 2026-01-23

### Fixed
* ([#14](https://github.com/koenhendriks/ha-eplucon/issues/14)) Config flow has been updated as of home assistant >2025.12 by [@reddevil82](https://github.com/reddevil82)
* ([#17](https://github.com/koenhendriks/ha-eplucon/issues/17)) Updated the Eplucon API client to handle device fetching and response validation more robustly by [@reddevil82](https://github.com/reddevil82)


### Updated
* Refactored sensor entity descriptions for clearer implementation and reduced duplication by [@reddevil82](https://github.com/reddevil82)
* Streamlined the coordinator's device update mechanism to ensure more accurate state representation in Home Assistant by [@reddevil82](https://github.com/reddevil82)

### Added
* Enhanced error handling and debugging outputs in API data fetching methods by [@reddevil82](https://github.com/reddevil82)


## [1.4.1](https://github.com/koenhendriks/ha-eplucon/releases/1.4.1) - 2025-03-23

### Fixed

- Fixed error when mapping json from API to CommonInfoDTO ([#23](https://github.com/koenhendriks/ha-eplucon/issues/23))

## [1.4.0](https://github.com/koenhendriks/ha-eplucon/releases/1.4.0) - 2025-02-03

### Added
* ([!18](https://github.com/koenhendriks/ha-eplucon/pull/18)) Adding HeatLoading Status and sensors by [@ArneDT](https://github.com/ArneDT)
* ([#19](https://github.com/koenhendriks/ha-eplucon/issues/19)) Added friendly text sensor (thanks to [@joopmartens](https://github.com/joopmartens)) for Heating Mode displaying the state as following:
    * Turned off
    * Turned on
    * Emergency operation
    * APX
  
### Fixed
* ([#15](https://github.com/koenhendriks/ha-eplucon/issues/15)) Total active power (and inverter temperature) is now parsed as float.
* ([#13](https://github.com/koenhendriks/ha-eplucon/issues/13)) Total active power is now in KiloWatt, Import and export energy are now divided by 100 where possible.

## [1.3.0](https://github.com/koenhendriks/ha-eplucon/releases/1.3.0) - 2024-11-05

### Added 
* ([#10](https://github.com/koenhendriks/ha-eplucon/issues/10)) Add option to enter custom endpoint for API
* ([#9](https://github.com/koenhendriks/ha-eplucon/issues/9)) Added friendly text sensor for Operation Mode displaying the state as following:
    *  Koeling
    * Verwarming
    * Auto th-TOUCH
    * Auto Wp
    * Haard

### Fixed
* ([#8](https://github.com/koenhendriks/ha-eplucon/issues/8)) Sensors with missing measurements
    * SPF
    * Position Expansion Ventil
    * Number of Starts
    * Operation Mode


## [1.2.2](https://github.com/koenhendriks/ha-eplucon/releases/1.2.2) - 2024-09-23

### Fixed
- Fixed [#4](https://github.com/koenhendriks/ha-eplucon/issues/4), Brine and Production Circulation Pump now have percentage as unit.

### Updated
- Updated `requirements.txt` to version `dacite` up until next major release ([#2](https://github.com/koenhendriks/ha-eplucon/issues/2)). 

## [1.2.1](https://github.com/koenhendriks/ha-eplucon/releases/1.2.1) - 2024-09-08

### Added
- Setup to only allow supported devices with a certain product type (`heat_pump` for now).
- Mock client to be used with testing specific API responses.

### Fixed
- Fixed [#1](https://github.com/koenhendriks/ha-eplucon/issues/1) by checking for supported devices.

## [1.2.0](https://github.com/koenhendriks/ha-eplucon/releases/1.2.0) - 2024-09-08


### Added
- All missing sensors from the API output:
  - Operation Mode
  - Seasonal Performance Factor (SPF)
  - Position Expansion Ventil
  - Number of Starts
  - Heating Mode
  - Warm Water
  - Alarm Active
  - Current Heating Pump State
  - Current Heating State

## [1.1.0](https://github.com/koenhendriks/ha-eplucon/releases/1.1.0) - 2024-09-02
### Added
- Homeassistant device info to map entities per device in the integration.
- Debugging logs for API calls to be able to trace received data.
- CI using GitHub Actions including HACS validation.
- Missing Binary sensors (as reported by [killer8](https://tweakers.net/gallery/304893/)):
  - Active WW request
  - Direct Outlet (DG1)
  - Mixture Outlet (SG2)
  - Mixture Outlet (SG3)
  - Mixture Outlet (SG4)  
  

### Changed
- Checking for existing value of entity is now stricter on entity value instead of global device `realtime_info`

### Removed
- Device name from default entity name

## [1.0.0](https://github.com/koenhendriks/ha-eplucon/releases/1.0.0) - 2024-08-28
### Added
- Initial release of the Eplucon Home Assistant Integration.
- Support for retrieving real-time device information from the Eplucon API.
- Added `DeviceDTO`, `RealtimeInfoDTO`, and `CommonInfoDTO` for structured data management.
- Integration with Home Assistant's sensor platform.
- Automatic sensor entity creation based on Eplucon devices and their real-time data.
- Configuration via Home Assistant's UI, including token-based authentication.
- Data fetching and update mechanism using Home Assistant's `DataUpdateCoordinator`.
- Error handling and logging for API errors and data fetching issues.

### Fixed
- Issues with sensor entity registration on restart.
- Corrected handling of DTO conversion from API responses.
- Addressed bug with entity setup causing entities to be marked as "no longer provided" after restart.

### Known Issues
- Some device data may be returned as empty lists (e.g., `heatpump` data) due to API response inconsistencies.
- Minor delays in data updates may occur depending on API response time.

[Unreleased]: https://github.com/your-repo/eplucon-home-assistant-integration/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/your-repo/eplucon-home-assistant-integration/releases/tag/v1.0.0
