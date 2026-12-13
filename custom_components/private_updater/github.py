"""Minimal GitHub REST client for the calls the updater needs."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import Any

import aiohttp

API_URL = "https://api.github.com"
API_VERSION = "2022-11-28"
PAGE_SIZE = 100
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)
DOWNLOAD_TIMEOUT = aiohttp.ClientTimeout(total=300)


class GitHubError(Exception):
    """GitHub could not be reached or answered with an error."""


class GitHubAuthError(GitHubError):
    """The token is invalid, expired or lacks access."""


class GitHubClient:
    def __init__(self, session: aiohttp.ClientSession, token: str) -> None:
        self._session = session
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
        }

    async def get_login(self) -> str:
        user = await self._get_json("/user")
        return user["login"]

    async def list_owned_repos(self) -> list[dict[str, Any]]:
        repos: list[dict[str, Any]] = []
        page = 1
        while True:
            batch = await self._get_json(
                "/user/repos",
                params={"affiliation": "owner", "per_page": PAGE_SIZE, "page": page},
            )
            repos.extend(batch)
            if len(batch) < PAGE_SIZE:
                return repos
            page += 1

    async def get_repo(self, full_name: str) -> dict[str, Any]:
        return await self._get_json(f"/repos/{full_name}")

    async def list_dir(self, full_name: str, path: str = "") -> list[dict[str, Any]]:
        """Entries of a folder on the default branch; empty if it does not exist."""
        entries = await self._get_json(f"/repos/{full_name}/contents/{path}", missing_ok=True)
        return entries if isinstance(entries, list) else []

    async def latest_release(self, full_name: str) -> dict[str, Any] | None:
        return await self._get_json(f"/repos/{full_name}/releases/latest", missing_ok=True)

    async def head_commit(self, full_name: str, branch: str) -> dict[str, Any]:
        return await self._get_json(f"/repos/{full_name}/commits/{branch}")

    async def download_zipball(self, full_name: str, ref: str) -> bytes:
        # GitHub redirects to codeload with a short-lived token in the URL; aiohttp
        # drops the Authorization header on that cross-host redirect, which is fine.
        async with self._request(
            f"/repos/{full_name}/zipball/{ref}", timeout=DOWNLOAD_TIMEOUT
        ) as resp:
            return await resp.read()

    async def _get_json(
        self, path: str, *, params: dict[str, Any] | None = None, missing_ok: bool = False
    ) -> Any:
        async with self._request(path, params=params, missing_ok=missing_ok) as resp:
            if resp.status == HTTPStatus.NOT_FOUND:
                return None
            return await resp.json()

    @asynccontextmanager
    async def _request(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        missing_ok: bool = False,
        timeout: aiohttp.ClientTimeout = REQUEST_TIMEOUT,
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        try:
            async with self._session.get(
                API_URL + path, headers=self._headers, params=params, timeout=timeout
            ) as resp:
                if resp.status == HTTPStatus.UNAUTHORIZED:
                    raise GitHubAuthError("GitHub rejected the token (401). Create a new token.")
                if resp.status >= HTTPStatus.BAD_REQUEST and not (
                    missing_ok and resp.status == HTTPStatus.NOT_FOUND
                ):
                    raise GitHubError(
                        f"GitHub answered {resp.status} for {path}. "
                        "Check that the token has read access to this repository."
                    )
                yield resp
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GitHubError(f"GitHub not reachable ({path}): {err}") from err
