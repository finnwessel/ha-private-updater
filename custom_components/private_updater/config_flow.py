"""Config flow (GitHub token, then repos) and options flow (repos)."""

from __future__ import annotations

import asyncio
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ACCESS_TOKEN
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_REPOS, DOMAIN
from .coordinator import PrivateUpdaterConfigEntry, async_resolve_repo
from .engine import InstallError, RepoMeta
from .github import GitHubAuthError, GitHubClient, GitHubError


async def async_list_installable_repos(client: GitHubClient) -> list[str]:
    """Own repos that have a hacs.json and an integration or a dist/ folder."""

    async def resolve(repo: dict[str, Any]) -> RepoMeta | None:
        try:
            return await async_resolve_repo(client, repo["full_name"], repo["default_branch"])
        except InstallError:
            return None

    metas = await asyncio.gather(*(resolve(repo) for repo in await client.list_owned_repos()))
    return sorted(meta.full_name for meta in metas if meta is not None)


def _repos_schema(choices: list[str], selected: list[str]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_REPOS, default=selected): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=choices, multiple=True, mode=selector.SelectSelectorMode.LIST
                )
            )
        }
    )


class PrivateUpdaterConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._token = ""
        self._login = ""
        self._choices: list[str] = []

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            token = user_input[CONF_ACCESS_TOKEN].strip()
            client = GitHubClient(async_get_clientsession(self.hass), token)
            try:
                login = await client.get_login()
                choices = await async_list_installable_repos(client)
            except GitHubAuthError:
                errors["base"] = "invalid_auth"
            except GitHubError:
                errors["base"] = "cannot_connect"
            else:
                if not choices:
                    errors["base"] = "no_repos"
                else:
                    self._token, self._login, self._choices = token, login, choices
                    return await self.async_step_repos()
        schema = vol.Schema(
            {
                vol.Required(CONF_ACCESS_TOKEN): selector.TextSelector(
                    selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                )
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_repos(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_REPOS]:
                return self.async_create_entry(
                    title=self._login,
                    data={CONF_ACCESS_TOKEN: self._token},
                    options={CONF_REPOS: user_input[CONF_REPOS]},
                )
            errors["base"] = "no_selection"
        return self.async_show_form(
            step_id="repos", data_schema=_repos_schema(self._choices, []), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: PrivateUpdaterConfigEntry,
    ) -> PrivateUpdaterOptionsFlow:
        return PrivateUpdaterOptionsFlow()


class PrivateUpdaterOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_REPOS]:
                return self.async_create_entry(data=user_input)
            errors["base"] = "no_selection"
        selected = self.config_entry.options[CONF_REPOS]
        try:
            choices = await async_list_installable_repos(self.config_entry.runtime_data.client)
        except GitHubError:
            return self.async_abort(reason="cannot_connect")
        # Keep selected repos visible even if GitHub no longer lists them.
        choices = sorted(set(choices) | set(selected))
        return self.async_show_form(
            step_id="init", data_schema=_repos_schema(choices, selected), errors=errors
        )
