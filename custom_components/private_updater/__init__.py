"""Private Updater: update entities for integrations and cards from private GitHub repos."""

from __future__ import annotations

from homeassistant.const import CONF_ACCESS_TOKEN, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
from .coordinator import PrivateUpdaterConfigEntry, PrivateUpdaterCoordinator
from .github import GitHubClient

PLATFORMS: list[Platform] = [Platform.UPDATE]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup_entry(hass: HomeAssistant, entry: PrivateUpdaterConfigEntry) -> bool:
    client = GitHubClient(async_get_clientsession(hass), entry.data[CONF_ACCESS_TOKEN])
    coordinator = PrivateUpdaterCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PrivateUpdaterConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_reload(hass: HomeAssistant, entry: PrivateUpdaterConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
