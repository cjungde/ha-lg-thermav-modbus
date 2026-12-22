"""The migration action against both real integrations on an in-memory unit.

Needs Home Assistant's test harness and a checkout of lg_heatpump, so it is run
from a directory that holds both integrations and lg_heatpump's test fixtures
(see tests/ha/README.md). The plain test run skips it.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
pytest.importorskip("custom_components.lg_heatpump")

from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lg_thermav_r290.migration import MAPPING

OLD = "lg_thermav_r290"
SERVICE = "migrate_to_lg_heatpump"
# optional limits: the mock serves none of them before the probe
OPTIONAL = {"compressor_modulation_limit", "power_limit", "power_limit_enable"}


async def _setup_both(hass, new_entry, host="192.168.1.50"):
    old = MockConfigEntry(
        domain=OLD,
        title="LG ThermaV R290",
        data={
            "connection_type": "tcp",
            "host": host,
            "port": 502,
            "slave_id": 1,
            "scan_interval": 30,
        },
    )
    old.add_to_hass(hass)
    new_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(old.entry_id)
    await hass.async_block_till_done()
    if new_entry.state is not ConfigEntryState.LOADED:
        await hass.config_entries.async_setup(new_entry.entry_id)
    await hass.async_block_till_done()
    return old


def _ids(hass, entry):
    prefix = f"{entry.entry_id}_"
    return {
        (e.domain, e.unique_id.removeprefix(prefix)): e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


async def _call(hass, **data):
    return await hass.services.async_call(
        OLD, SERVICE, data, blocking=True, return_response=True
    )


async def test_every_mapped_key_exists(hass, patched_connection, mock_config_entry):
    """A typo in the table would silently leave an entity behind."""
    old = await _setup_both(hass, mock_config_entry)
    old_keys, new_keys = _ids(hass, old), _ids(hass, mock_config_entry)

    for (platform, old_key), new_key in MAPPING.items():
        if new_key in OPTIONAL:
            continue
        assert (platform, old_key) in old_keys, old_key
        assert (platform, new_key) in new_keys, new_key
    assert len({(p, n) for (p, _), n in MAPPING.items()}) == len(MAPPING)


async def test_the_preview_changes_nothing(hass, patched_connection, mock_config_entry):
    old = await _setup_both(hass, mock_config_entry)
    before = {e.entity_id for e in er.async_get(hass).entities.values()}

    report = await _call(hass)

    assert report["mode"] == "preview"
    assert len(report["rename"]) == len(MAPPING) - len(OPTIONAL)
    assert "switch.lg_thermav_r290_dhw" in report["without_counterpart"]
    assert old.disabled_by is None
    assert {e.entity_id for e in er.async_get(hass).entities.values()} == before


async def test_the_migration_hands_over_the_ids(
    hass, patched_connection, mock_config_entry
):
    old = await _setup_both(hass, mock_config_entry)
    planned = (await _call(hass))["rename"]
    registry = er.async_get(hass)
    owners = {r["to"]: registry.async_get(r["from"]).unique_id for r in planned}

    report = await _call(hass, confirm=True)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert report["rename"] == planned
    assert old.disabled_by is ConfigEntryDisabler.USER
    for entity_id, unique_id in owners.items():
        entry = registry.async_get(entity_id)
        assert entry.platform == "lg_heatpump"
        assert entry.unique_id == unique_id
    # an entity the user had in use is enabled although the successor disables it
    pressure = registry.async_get("sensor.lg_thermav_r290_water_pressure")
    assert pressure.disabled_by is None
    assert hass.states.get("sensor.lg_thermav_r290_water_pressure") is not None
    assert hass.states.get("sensor.lg_thermav_r290_outdoor_temperature") is not None


async def test_a_second_run_finds_no_old_entry(
    hass, patched_connection, mock_config_entry
):
    await _setup_both(hass, mock_config_entry)
    await _call(hass, confirm=True)
    await hass.async_block_till_done(wait_background_tasks=True)

    with pytest.raises(ServiceValidationError):
        await _call(hass, confirm=True)


async def test_a_different_address_is_refused(
    hass, patched_connection, mock_config_entry
):
    old = await _setup_both(hass, mock_config_entry, host="192.168.1.51")

    with pytest.raises(ServiceValidationError):
        await _call(hass, confirm=True)
    assert old.disabled_by is None


async def test_the_flow_rate_statistics_keep_counting(
    hass, patched_connection, mock_config_entry
):
    """Only the spelling of the unit differs; statistics must not stop at it."""
    await _setup_both(hass, mock_config_entry)
    hass.config.components.add("recorder")
    target = (
        "custom_components.lg_thermav_r290.migration.async_update_statistics_metadata"
    )

    with patch(target) as update:
        await _call(hass, confirm=True)

    update.assert_called_once_with(
        hass,
        "sensor.lg_thermav_r290_flow_rate",
        new_unit_class="volume_flow_rate",
        new_unit_of_measurement="L/min",
    )
