from collections import Counter


async def async_get_config_entry_diagnostics(hass, entry):
    coordinator = entry.runtime_data
    devices = coordinator.data or []
    return {
        "module_types": dict(Counter(d.type for d in devices)),
        "flat_controllers": sum(bool(d.realtime_info and d.realtime_info.flat) for d in devices),
        "zones": sum(len(d.zones or []) for d in devices),
        "failed_resources": dict(Counter(k for _, k in coordinator.failures)),
        "blocked_installations": len(coordinator.blocked),
        "retry_after": coordinator.retry_after,
    }
