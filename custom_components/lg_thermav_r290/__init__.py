"""LG ThermaV R290 Modbus integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .coordinator import LGThermaVCoordinator
from .migration import async_setup_services

PLATFORMS = ["sensor", "binary_sensor", "switch", "button", "number", "select"]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = LGThermaVCoordinator(hass, entry)
    # Read the stored capability file now; what of it may be believed is
    # decided inside the first poll, once the device has said what it is.
    # Both happen before the platforms are set up, so a device whose optional
    # registers are already known needs no probe and its entities exist from
    # the first second.
    await coordinator.async_load_capabilities()
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # The shared connection closes itself when its last unit holder unloads,
        # so there is no client of our own left to close here.
        hass.data[DOMAIN].pop(entry.entry_id)
    return unloaded


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
