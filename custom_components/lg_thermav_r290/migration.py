"""Hand the entity IDs of this integration over to its successor, lg_heatpump.

Renaming a new entity to the ID of the old one makes Home Assistant continue
history and statistics under that ID, so automations and dashboards keep
working. Everything here goes through the registries: no file access, no SSH.

Only entities with a counterpart of the same platform and the same kind of value
are handed over. Setpoints, the two selects whose options differ and everything
the successor does not offer stay out; the action reports them.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.recorder.statistics import (
    async_update_statistics_metadata,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_register_admin_service
import voluptuous as vol

from .const import CONF_SLAVE_ID, DOMAIN

NEW_DOMAIN = "lg_heatpump"
SERVICE_MIGRATE = "migrate_to_lg_heatpump"
ATTR_CONFIRM = "confirm"

# (platform, key of this integration) -> key of lg_heatpump
MAPPING: dict[tuple[str, str], str] = {
    ("binary_sensor", "di_backup_heater_step1"): "backup_heater_step_1",
    ("binary_sensor", "di_backup_heater_step2"): "backup_heater_step_2",
    ("binary_sensor", "di_compressor"): "compressor",
    ("binary_sensor", "di_cooling"): "cooling",
    ("binary_sensor", "di_defrosting"): "defrosting",
    ("binary_sensor", "di_dhw_boost_heater"): "dhw_boost_heater",
    ("binary_sensor", "di_dhw_heating"): "dhw_heating",
    ("binary_sensor", "di_dhw_tank_desinfection"): "dhw_disinfection",
    ("binary_sensor", "di_emergency_dhw"): "emergency_operation_dhw",
    ("binary_sensor", "di_emergency_heating_cooling"): "emergency_operation_space",
    ("binary_sensor", "di_error"): "error",
    ("binary_sensor", "di_ext_water_pump"): "external_water_pump",
    ("binary_sensor", "di_mix_pump"): "mixing_pump",
    ("binary_sensor", "di_silent_mode"): "silent_mode",
    ("binary_sensor", "di_solar_pump"): "solar_pump",
    ("binary_sensor", "di_water_flow"): "water_flow",
    ("binary_sensor", "di_water_pump"): "water_pump",
    ("number", "compressor_modulation_limit"): "compressor_modulation_limit",
    ("number", "power_limit"): "power_limit",
    ("number", "shift_value_circuit1"): "shift_in_auto_mode_circuit_1",
    ("number", "shift_value_circuit2"): "shift_in_auto_mode_circuit_2",
    ("sensor", "backup_heater_outlet_temp"): "backup_heater_outlet_temperature",
    ("sensor", "compressor_rpm"): "compressor_speed",
    ("sensor", "dhw_water_temp"): "dhw_tank_temperature",
    ("sensor", "error_code"): "error_code",
    ("sensor", "flow_rate"): "water_flow_rate",
    ("sensor", "flow_temp_circle_2"): "water_outlet_temperature_circuit_2",
    ("sensor", "high_pressure"): "refrigerant_high_pressure",
    ("sensor", "inlet_temp"): "water_inlet_temperature",
    ("sensor", "low_pressure"): "refrigerant_low_pressure",
    ("sensor", "odu_operation_cycle"): "odu_operation_cycle",
    ("sensor", "optional_registers"): "optional_registers",
    ("sensor", "outlet_temp"): "water_outlet_temperature",
    ("sensor", "outside_temp"): "outdoor_temperature",
    ("sensor", "room_air_temp_circuit1"): "room_air_temperature_circuit_1",
    ("sensor", "room_air_temp_circuit2_in"): "room_air_temperature_circuit_2",
    ("sensor", "solar_collector_temp"): "solar_collector_temperature",
    ("sensor", "temp_after_vaporiser"): "evaporator_outlet_temperature",
    ("sensor", "temp_before_vaporiser"): "evaporator_inlet_temperature",
    ("sensor", "temp_heatgas"): "discharge_temperature",
    ("sensor", "temp_liquid_gas"): "liquid_pipe_temperature",
    ("sensor", "temp_suction"): "suction_temperature",
    ("sensor", "water_pressure"): "water_pressure",
    ("switch", "hauptschalter"): "heating_circuit",
    ("switch", "power_limit_enable"): "power_limit_enable",
    ("switch", "silent_mode"): "silent_mode",
}


def _keep_statistics(
    hass: HomeAssistant, source: er.RegistryEntry, successor: er.RegistryEntry
) -> None:
    """Carry long-term statistics over a unit that is only spelled differently.

    This integration reported the flow rate in "l/min", the successor uses Home
    Assistant's "L/min". Left alone, statistics for the ID would stop there.
    """
    before, after = source.unit_of_measurement, successor.unit_of_measurement
    if (before, after) == ("l/min", "L/min") and "recorder" in hass.config.components:
        async_update_statistics_metadata(
            hass,
            source.entity_id,
            new_unit_class="volume_flow_rate",
            new_unit_of_measurement=after,
        )


def _endpoint(entry: ConfigEntry, unit_key: str) -> tuple[str, int, int]:
    return (
        str(entry.data.get("host", "")).strip().lower(),
        int(entry.data.get("port", 0)),
        int(entry.data.get(unit_key, 1)),
    )


def _find_pair(hass: HomeAssistant) -> tuple[ConfigEntry, ConfigEntry]:
    """Return the one old entry and the lg_heatpump entry for the same unit."""
    pairs = [
        (old, new)
        for old in hass.config_entries.async_entries(DOMAIN)
        for new in hass.config_entries.async_entries(NEW_DOMAIN)
        if not old.disabled_by
        and _endpoint(old, CONF_SLAVE_ID) == _endpoint(new, "unit_id")
    ]
    if len(pairs) != 1:
        # none: not set up yet, or a different address; several: two heat pumps
        key = "no_successor" if not pairs else "several_heat_pumps"
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key=key)
    old, new = pairs[0]
    if new.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="successor_not_loaded"
        )
    return old, new


def _entities(
    registry: er.EntityRegistry, entry: ConfigEntry
) -> dict[tuple[str, str], er.RegistryEntry]:
    prefix = f"{entry.entry_id}_"
    return {
        (item.domain, item.unique_id.removeprefix(prefix)): item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


def _plan(
    old: dict[tuple[str, str], er.RegistryEntry],
    new: dict[tuple[str, str], er.RegistryEntry],
) -> tuple[list[tuple[er.RegistryEntry, er.RegistryEntry]], list[str]]:
    """Return the (old, new) pairs to hand over and the IDs left without one."""
    pairs: list[tuple[er.RegistryEntry, er.RegistryEntry]] = []
    left: list[str] = []
    for key, item in sorted(old.items()):
        platform, _ = key
        successor = new.get((platform, MAPPING[key])) if key in MAPPING else None
        if successor is None:
            left.append(item.entity_id)
        else:
            pairs.append((item, successor))
    return pairs, left


async def _async_migrate(call: ServiceCall) -> ServiceResponse:
    """Preview or carry out the handover."""
    hass = call.hass
    confirm: bool = call.data[ATTR_CONFIRM]
    old_entry, new_entry = _find_pair(hass)
    registry = er.async_get(hass)
    # Taken before the old entry is disabled, which marks its entities disabled.
    old = _entities(registry, old_entry)
    in_use = {item.entity_id for item in old.values() if item.disabled_by is None}

    if confirm:
        # Unloaded first, so that no running entity holds an ID. Disabled and not
        # deleted: after a restart it must not register its entities again.
        await hass.config_entries.async_set_disabled_by(
            old_entry.entry_id, ConfigEntryDisabler.USER
        )

    pairs, left = _plan(old, _entities(registry, new_entry))
    # a disabled old entity stays disabled; one in use must not end up disabled
    enable = [
        source.entity_id
        for source, successor in pairs
        if source.entity_id in in_use
        and successor.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    ]
    report: dict[str, Any] = {
        "mode": "migrated" if confirm else "preview",
        "rename": [
            {"from": successor.entity_id, "to": source.entity_id}
            for source, successor in pairs
        ],
        "enable": enable,
        "without_counterpart": left,
    }
    if not confirm:
        return report

    # No await from here on: the registry never shows a half finished handover.
    for source, successor in pairs:
        _keep_statistics(hass, source, successor)
        registry.async_remove(source.entity_id)
        changes: dict[str, Any] = {"new_entity_id": source.entity_id}
        if source.entity_id in enable:
            changes["disabled_by"] = None
        registry.async_update_entity(successor.entity_id, **changes)
    hass.config_entries.async_schedule_reload(new_entry.entry_id)
    return report


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the migration action."""
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_MIGRATE,
        _async_migrate,
        schema=vol.Schema({vol.Optional(ATTR_CONFIRM, default=False): bool}),
        supports_response=SupportsResponse.OPTIONAL,
    )
