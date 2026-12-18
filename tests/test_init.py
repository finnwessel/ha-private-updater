"""Config flow, update entities and installs against a mocked GitHub API."""

import json
from pathlib import Path

import pytest
from homeassistant import config_entries
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.const import CONF_ACCESS_TOKEN, STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.private_updater.const import CONF_REPOS, DOMAIN
from custom_components.private_updater.github import API_URL

from .test_engine import make_zip

TOKEN = "github_pat_test"
INTEGRATION_REPO = "example/ha-demo"
PLUGIN_REPO = "example/ha-demo-card"
OTHER_REPO = "example/notes"
CARD_SHA = "3e7e974aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def _dir(*names: str, kind: str = "file") -> list[dict]:
    return [{"name": name, "type": kind} for name in names]


@pytest.fixture
def github(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    repos = [
        {"full_name": name, "default_branch": "main"}
        for name in (INTEGRATION_REPO, PLUGIN_REPO, OTHER_REPO)
    ]
    aioclient_mock.get(f"{API_URL}/user", json={"login": "example"})
    aioclient_mock.get(f"{API_URL}/user/repos", json=repos)
    for repo in repos:
        aioclient_mock.get(f"{API_URL}/repos/{repo['full_name']}", json=repo)

    aioclient_mock.get(
        f"{API_URL}/repos/{INTEGRATION_REPO}/contents/",
        json=_dir("hacs.json", "README.md") + _dir("custom_components", kind="dir"),
    )
    aioclient_mock.get(
        f"{API_URL}/repos/{INTEGRATION_REPO}/contents/custom_components",
        json=_dir("__init__.py") + _dir("demo", kind="dir"),
    )
    aioclient_mock.get(
        f"{API_URL}/repos/{INTEGRATION_REPO}/releases/latest",
        json={"tag_name": "v1.1.0", "name": "v1.1.0", "body": "Fixes", "html_url": "https://x"},
    )
    aioclient_mock.get(
        f"{API_URL}/repos/{INTEGRATION_REPO}/zipball/v1.1.0",
        content=make_zip(
            {
                "custom_components/demo/__init__.py": "",
                "custom_components/demo/manifest.json": json.dumps({"version": "1.1.0"}),
            }
        ),
    )

    aioclient_mock.get(
        f"{API_URL}/repos/{PLUGIN_REPO}/contents/",
        json=_dir("hacs.json") + _dir("dist", "src", kind="dir"),
    )
    aioclient_mock.get(f"{API_URL}/repos/{PLUGIN_REPO}/releases/latest", status=404)
    aioclient_mock.get(
        f"{API_URL}/repos/{PLUGIN_REPO}/commits/main",
        json={"sha": CARD_SHA, "commit": {"message": "Card: new tile\n\nDetails"}},
    )
    aioclient_mock.get(
        f"{API_URL}/repos/{PLUGIN_REPO}/zipball/{CARD_SHA}",
        content=make_zip({"dist/demo-card.js": "console.info('card')"}),
    )

    aioclient_mock.get(f"{API_URL}/repos/{OTHER_REPO}/contents/", json=_dir("notes.md"))
    return aioclient_mock


@pytest.fixture
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    hass.config.config_dir = str(tmp_path)
    installed = tmp_path / "custom_components" / "demo"
    installed.mkdir(parents=True)
    (installed / "manifest.json").write_text(json.dumps({"version": "1.0.0"}))
    return tmp_path


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="example",
        data={CONF_ACCESS_TOKEN: TOKEN},
        options={CONF_REPOS: [INTEGRATION_REPO, PLUGIN_REPO]},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow_offers_installable_repos(hass: HomeAssistant, github) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: f" {TOKEN} "}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "repos"
    options = result["data_schema"].schema[CONF_REPOS].config["options"]
    assert options == [INTEGRATION_REPO, PLUGIN_REPO]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_REPOS: []})
    assert result["errors"] == {"base": "no_selection"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REPOS: [PLUGIN_REPO]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "example"
    assert result["data"] == {CONF_ACCESS_TOKEN: TOKEN}
    assert result["options"] == {CONF_REPOS: [PLUGIN_REPO]}


async def test_config_flow_invalid_token(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{API_URL}/user", status=401)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ACCESS_TOKEN: TOKEN}
    )
    assert result["errors"] == {"base": "invalid_auth"}


async def test_entities_show_versions(hass: HomeAssistant, github, config_dir) -> None:
    await _setup(hass)

    integration = hass.states.get("update.ha_demo")
    assert integration.state == STATE_ON
    assert integration.attributes["installed_version"] == "1.0.0"
    assert integration.attributes["latest_version"] == "1.1.0"
    assert integration.attributes["entity_picture"] == "/api/brands/integration/demo/icon.png"

    card = hass.states.get("update.ha_demo_card")
    assert card.state == STATE_UNKNOWN
    assert card.attributes["installed_version"] is None
    assert card.attributes["latest_version"] == "3e7e974"
    assert card.attributes["release_summary"] == "Card: new tile"
    assert card.attributes["entity_picture"] == ("/api/brands/integration/private_updater/icon.png")


async def test_install_integration_asks_for_restart(
    hass: HomeAssistant, github, config_dir
) -> None:
    await _setup(hass)

    await hass.services.async_call(
        "update", "install", {"entity_id": "update.ha_demo"}, blocking=True
    )

    manifest = json.loads((config_dir / "custom_components/demo/manifest.json").read_text())
    assert manifest["version"] == "1.1.0"
    assert hass.states.get("update.ha_demo").state == STATE_OFF
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "restart_required_demo")
    assert issue is not None
    assert issue.is_fixable
    assert issue.translation_placeholders == {"name": "ha-demo", "version": "1.1.0"}

    # The repair offers a button that restarts Home Assistant.
    restarts = async_mock_service(hass, "homeassistant", "restart")
    assert await async_setup_component(hass, "repairs", {})
    flows = hass.data["repairs"]["flow_manager"]
    result = await flows.async_init(DOMAIN, context={"issue_id": "restart_required_demo"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    result = await flows.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(restarts) == 1
    assert ir.async_get(hass).async_get_issue(DOMAIN, "restart_required_demo") is None


async def test_install_plugin_records_commit(hass: HomeAssistant, github, config_dir) -> None:
    entry = await _setup(hass)

    await hass.services.async_call(
        "update", "install", {"entity_id": "update.ha_demo_card"}, blocking=True
    )

    card_file = config_dir / "www/private_updater/ha-demo-card/demo-card.js"
    assert card_file.read_text() == "console.info('card')"
    assert hass.states.get("update.ha_demo_card").state == STATE_OFF
    assert ir.async_get(hass).async_get_issue(DOMAIN, "restart_required_ha-demo-card") is None

    # The recorded version survives a reload.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    state = hass.states.get("update.ha_demo_card")
    assert state.attributes["installed_version"] == "3e7e974"
    assert state.state == STATE_OFF


async def _add_resource(hass: HomeAssistant, url: str) -> str:
    assert await async_setup_component(hass, "lovelace", {})
    resources = hass.data[LOVELACE_DATA].resources
    item = await resources.async_create_item({"res_type": "module", "url": url})
    return item["id"]


async def test_install_plugin_bumps_resource_version(
    hass: HomeAssistant, github, config_dir
) -> None:
    own = await _add_resource(hass, "/local/private_updater/ha-demo-card/demo-card.js?v=old")
    other = await _add_resource(hass, "/local/community/other/other.js?v=1")
    await _setup(hass)

    await hass.services.async_call(
        "update", "install", {"entity_id": "update.ha_demo_card"}, blocking=True
    )

    urls = {item["id"]: item["url"] for item in hass.data[LOVELACE_DATA].resources.async_items()}
    assert urls[own] == "/local/private_updater/ha-demo-card/demo-card.js?v=3e7e974"
    assert urls[other] == "/local/community/other/other.js?v=1"


async def test_install_plugin_without_lovelace_resources(
    hass: HomeAssistant, github, config_dir
) -> None:
    await _setup(hass)

    await hass.services.async_call(
        "update", "install", {"entity_id": "update.ha_demo_card"}, blocking=True
    )

    assert hass.states.get("update.ha_demo_card").state == STATE_OFF
