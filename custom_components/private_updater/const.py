"""Constants for Private Updater."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "private_updater"

CONF_REPOS = "repos"

UPDATE_INTERVAL = timedelta(hours=3)
STORAGE_VERSION = 1
ISSUE_RESTART_REQUIRED = "restart_required"
