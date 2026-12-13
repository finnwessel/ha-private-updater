"""One update entity per selected repo."""

from __future__ import annotations

from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, ISSUE_RESTART_REQUIRED
from .coordinator import PrivateUpdaterConfigEntry, PrivateUpdaterCoordinator
from .engine import InstallError, RepoKind, RepoState, VersionSource
from .github import GitHubError

BRAND_ICON_URL = "/api/brands/integration/{domain}/icon.png"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PrivateUpdaterConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(RepoUpdateEntity(coordinator, name) for name in coordinator.data)


class RepoUpdateEntity(CoordinatorEntity[PrivateUpdaterCoordinator], UpdateEntity):
    _attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.RELEASE_NOTES

    def __init__(self, coordinator: PrivateUpdaterCoordinator, full_name: str) -> None:
        super().__init__(coordinator)
        self._full_name = full_name
        meta = self._repo.meta
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{full_name}"
        self._attr_name = meta.name
        self._attr_title = meta.name

    @property
    def _repo(self) -> RepoState:
        return self.coordinator.data[self._full_name]

    @property
    def installed_version(self) -> str | None:
        return self._repo.installed

    @property
    def latest_version(self) -> str:
        return self._repo.remote.version

    @property
    def release_summary(self) -> str | None:
        return self._repo.remote.summary

    @property
    def release_url(self) -> str | None:
        return self._repo.remote.url

    @property
    def entity_picture(self) -> str | None:
        # Integrations show their own brand icon (HA falls back to a placeholder);
        # cards have no domain and keep the updater's icon.
        meta = self._repo.meta
        if meta.kind is RepoKind.INTEGRATION:
            return BRAND_ICON_URL.format(domain=meta.slug)
        return super().entity_picture

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        meta = self._repo.meta
        return {"repository": meta.full_name, "kind": meta.kind.value, "slug": meta.slug}

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        # Commit SHAs have no order; any other commit than the installed one is newer.
        if self._repo.remote.source is VersionSource.COMMIT:
            return True
        return super().version_is_newer(latest_version, installed_version)

    async def async_release_notes(self) -> str | None:
        return self._repo.remote.notes

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        try:
            state = await self.coordinator.async_install(self._full_name)
        except (GitHubError, InstallError, OSError) as err:
            raise HomeAssistantError(f"Installing {self._full_name} failed: {err}") from err
        if state.meta.kind is RepoKind.INTEGRATION:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{ISSUE_RESTART_REQUIRED}_{state.meta.slug}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_RESTART_REQUIRED,
                translation_placeholders={
                    "name": state.meta.name,
                    "version": state.installed or "",
                },
            )
