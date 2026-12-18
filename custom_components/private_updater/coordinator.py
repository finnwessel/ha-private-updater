"""Polls GitHub for the latest version of each selected repo and installs it."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_REPOS, DOMAIN, STORAGE_VERSION, UPDATE_INTERVAL
from .engine import (
    INTEGRATION_DIR,
    InstallError,
    RepoKind,
    RepoMeta,
    RepoState,
    VersionSource,
    bump_resource_url,
    classify_repo,
    install_from_archive,
    installed_version,
    version_from_commit,
    version_from_release,
)
from .github import GitHubClient, GitHubError

_LOGGER = logging.getLogger(__name__)

PLUGIN_WWW_DIR = "www"

type PrivateUpdaterConfigEntry = ConfigEntry[PrivateUpdaterCoordinator]


async def async_resolve_repo(client: GitHubClient, full_name: str, default_branch: str) -> RepoMeta:
    """Look at the repo layout; raises InstallError if it is not installable."""
    root = await client.list_dir(full_name)
    root_names = [entry["name"] for entry in root]
    integration_dirs: list[str] = []
    if INTEGRATION_DIR in root_names:
        integration_dirs = [
            entry["name"]
            for entry in await client.list_dir(full_name, INTEGRATION_DIR)
            if entry["type"] == "dir"
        ]
    return classify_repo(full_name, default_branch, root_names, integration_dirs)


def _read_manifest_version(path: Path) -> str | None:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("version")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as err:
        _LOGGER.warning("Cannot read %s, treating it as not installed: %s", path, err)
        return None


class PrivateUpdaterCoordinator(DataUpdateCoordinator[dict[str, RepoState]]):
    config_entry: PrivateUpdaterConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: PrivateUpdaterConfigEntry, client: GitHubClient
    ) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=UPDATE_INTERVAL
        )
        self.client = client
        self._repos: list[str] = entry.options[CONF_REPOS]
        self._metas: dict[str, RepoMeta] = {}
        # Installed version per repo as recorded by this updater (full_name -> version).
        self._store: Store[dict[str, str]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._recorded: dict[str, str] = {}

    def target_path(self, meta: RepoMeta) -> Path:
        if meta.kind is RepoKind.INTEGRATION:
            return Path(self.hass.config.path(INTEGRATION_DIR, meta.slug))
        return Path(self.hass.config.path(PLUGIN_WWW_DIR, DOMAIN, meta.slug))

    async def _async_setup(self) -> None:
        self._recorded = await self._store.async_load() or {}

    async def _async_update_data(self) -> dict[str, RepoState]:
        try:
            return dict(
                zip(
                    self._repos,
                    await asyncio.gather(*(self._fetch_state(name) for name in self._repos)),
                    strict=True,
                )
            )
        except (GitHubError, InstallError) as err:
            raise UpdateFailed(str(err)) from err

    async def _fetch_state(self, full_name: str) -> RepoState:
        meta = self._metas.get(full_name)
        if meta is None:
            repo = await self.client.get_repo(full_name)
            meta = await async_resolve_repo(self.client, full_name, repo["default_branch"])
            self._metas[full_name] = meta

        release = await self.client.latest_release(full_name)
        if release is not None:
            remote = version_from_release(release)
        else:
            remote = version_from_commit(
                await self.client.head_commit(full_name, meta.default_branch)
            )
        return RepoState(meta, remote, await self._installed(meta, remote.source))

    async def _installed(self, meta: RepoMeta, source: VersionSource) -> str | None:
        manifest_version = None
        if meta.kind is RepoKind.INTEGRATION:
            manifest_version = await self.hass.async_add_executor_job(
                _read_manifest_version, self.target_path(meta) / "manifest.json"
            )
        return installed_version(meta, source, manifest_version, self._recorded.get(meta.full_name))

    async def async_install(self, full_name: str) -> RepoState:
        """Download and install the latest version; returns the new state."""
        state = self.data[full_name]
        archive = await self.client.download_zipball(full_name, state.remote.ref)
        await self.hass.async_add_executor_job(
            install_from_archive, archive, state.meta.archive_dir, self.target_path(state.meta)
        )
        self._recorded[full_name] = state.remote.version
        await self._store.async_save(self._recorded)
        if state.meta.kind is RepoKind.PLUGIN:
            await self._async_bump_resources(state.meta, state.remote.version)
        new_state = RepoState(
            state.meta, state.remote, await self._installed(state.meta, state.remote.source)
        )
        self.async_set_updated_data({**self.data, full_name: new_state})
        return new_state

    async def _async_bump_resources(self, meta: RepoMeta, version: str) -> None:
        """Point registered card resources at the new version so browsers refetch the file.

        Only touches resources below ``/local/private_updater/<repo>/`` and only in storage
        mode; a missing or YAML-managed resource is left alone.
        """
        lovelace = self.hass.data.get(LOVELACE_DATA)
        resources = getattr(lovelace, "resources", None)
        if not isinstance(resources, ResourceStorageCollection):
            _LOGGER.debug("Lovelace resources are not in storage mode, not updating %s", meta.slug)
            return
        prefix = f"/local/{DOMAIN}/{meta.slug}/"
        try:
            if not resources.loaded:
                await resources.async_load()
                resources.loaded = True
            for item in list(resources.async_items()):
                new_url = bump_resource_url(item["url"], prefix, version)
                if new_url is not None:
                    await resources.async_update_item(item["id"], {"url": new_url})
                    _LOGGER.info("Resource %s now %s", item["url"], new_url)
        except (HomeAssistantError, KeyError, ValueError) as err:
            _LOGGER.warning("Could not update the resource of %s: %s", meta.full_name, err)
