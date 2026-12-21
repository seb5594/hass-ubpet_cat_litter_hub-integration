"""Config flows use only compatible locally saved application keys."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME

from custom_components.ubpet_cat_litter_hub.cloud_http import (
    UbpetAccountNotFoundError,
    UbpetAppRejectedError,
    UbpetAuthenticationError,
)
from custom_components.ubpet_cat_litter_hub.config_flow import UbpetConfigFlow
from custom_components.ubpet_cat_litter_hub.const import DOMAIN, LEGACY_DOMAIN
from custom_components.ubpet_cat_litter_hub.providers import PROVIDERS, credentials, endpoint, predefined_app_key


async def run_login(_connect, data, alternatives):
    """Stand-in for the executor job: the server accepts the selected profile without devices."""
    return data, []


def configured_flow(provider="upet", region="eu", saved_key="saved-app-key", saved_domain=DOMAIN):
    saved = SimpleNamespace(entry_id="previous", data={
        "account": "first@example.test", "password": "private-login", "app_key": saved_key,
        "base_url": endpoint(provider, region), **credentials(provider, region),
    })
    manager = SimpleNamespace(async_entries=lambda domain: [saved] if domain == saved_domain else [])
    flow = UbpetConfigFlow()
    flow.hass = SimpleNamespace(config_entries=manager, config=SimpleNamespace(country="DE", time_zone="Europe/Berlin"),
                                async_add_executor_job=AsyncMock(side_effect=run_login))
    flow._async_current_entries = MagicMock(return_value=[saved] if saved_domain == DOMAIN else [])
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    return flow


@pytest.mark.parametrize("domain", [DOMAIN, LEGACY_DOMAIN])
async def test_new_account_reuses_the_exact_local_profile_without_exposing_the_key(domain):
    flow = configured_flow(saved_domain=domain)
    form = await flow.async_step_account()
    assert "app_key" not in {field.schema for field in form["data_schema"].schema}
    result = await flow.async_step_account({"region": "eu", "country": "DE", CONF_USERNAME: "second@example.test",
                                            CONF_PASSWORD: "second-password"})
    assert result["type"] == "create_entry"
    assert result["data"]["app_key"] == "saved-app-key"
    assert result["data"]["password"] == "second-password"
    flow.hass.async_add_executor_job.assert_awaited_once()


@pytest.mark.parametrize(("provider", "region"), [("robotail", "eu"), ("upet", "na"), ("upet", "ru")])
async def test_other_profiles_use_their_predefined_key_instead_of_a_mismatched_local_key(provider, region):
    flow = configured_flow()
    flow._provider = provider
    result = await flow.async_step_account({"region": region, "country": "DE", CONF_USERNAME: "second@example.test",
                                            CONF_PASSWORD: "second-password"})
    assert result["type"] == "create_entry"
    assert result["data"]["app_key"] != "saved-app-key"


async def test_explicit_input_overrides_a_saved_application_key():
    flow = configured_flow()
    result = await flow.async_step_account({"region": "eu", "country": "DE", CONF_USERNAME: "second@example.test",
                                            CONF_PASSWORD: "second-password", "app_key": "replacement-key"})
    assert result["data"]["app_key"] == "replacement-key"


async def test_conflicting_local_keys_fall_back_to_the_predefined_profile():
    flow = configured_flow()
    first = flow.hass.config_entries.async_entries(DOMAIN)[0]
    conflict = SimpleNamespace(entry_id="conflict", data={**first.data, "app_key": "other-key"})
    with patch.object(flow.hass.config_entries, "async_entries", side_effect=lambda domain: [first, conflict] if domain == DOMAIN else []):
        result = await flow.async_step_account({"region": "eu", "country": "DE", CONF_USERNAME: "third@example.test",
                                                CONF_PASSWORD: "third-password"})
    assert result["type"] == "create_entry"
    assert result["data"]["app_key"] not in {"saved-app-key", "other-key"}


@pytest.mark.parametrize(("provider", "region"), [(name, region) for name, p in PROVIDERS.items() for region in p.regions])
async def test_every_published_provider_profile_supports_fresh_setup(provider, region):
    import hashlib

    flow = configured_flow()
    flow._provider = provider
    flow.hass.config_entries.async_entries = lambda domain: []
    flow._async_current_entries.return_value = []
    form = await flow.async_step_account()
    field_names = {field.schema for field in form["data_schema"].schema}
    known_key = predefined_app_key(provider, region)

    if known_key:
        assert "app_key" not in field_names
        input_data = {"region": region, "country": "DE", CONF_USERNAME: "new@example.test",
                      CONF_PASSWORD: "new-password"}
    else:
        assert "app_key" in field_names
        input_data = {"region": region, "country": "DE", CONF_USERNAME: "new@example.test",
                      CONF_PASSWORD: "new-password", "app_key": "user-supplied-key"}

    result = await flow.async_step_account(input_data)
    assert result["type"] == "create_entry"

    if known_key:
        actual = hashlib.sha256(result["data"]["app_key"].encode()).hexdigest()
        expected = hashlib.sha256(known_key.encode()).hexdigest()
        assert actual == expected
    else:
        assert result["data"]["app_key"] == "user-supplied-key"


async def test_advanced_override_is_empty_and_never_prefills_a_saved_key():
    import voluptuous as vol

    flow = configured_flow()
    flow.context = {**flow.context, "show_advanced_options": True}
    form = await flow.async_step_account()
    key = next(field for field in form["data_schema"].schema if field.schema == "app_key")
    assert isinstance(key, vol.Optional) and key.default is vol.UNDEFINED


async def test_custom_app_identity_never_receives_a_standard_profile_key():
    flow = configured_flow()
    old = {"provider": "upet", "region": "eu", "app_id": "custom-app", "product": "custom-product"}
    result, errors = await flow._async_submit({"region": "eu", "country": "DE", CONF_USERNAME: "new@example.test",
                                               CONF_PASSWORD: "new-password"}, old)
    assert result is None and errors == {"app_key": "app_key_required"}
    flow.hass.async_add_executor_job.assert_not_awaited()


async def test_plain_provider_profile_offers_the_other_known_apps_of_the_server():
    flow = configured_flow()
    flow.hass.config_entries.async_entries = lambda domain: []
    await flow._async_submit({"region": "eu", "country": "DE", CONF_USERNAME: "new@example.test",
                              CONF_PASSWORD: "pw"}, {})
    _, data, alternatives = flow.hass.async_add_executor_job.await_args.args
    assert data["app_id"] == credentials("upet", "eu")["app_id"]
    assert {app["app_id"] for app in alternatives} == {
        credentials(name, "eu")["app_id"] for name in ("airpet", "robotail")
    }
    assert all(app["app_key"] for app in alternatives)


async def test_advanced_app_and_server_are_used_without_searching_other_profiles():
    flow = configured_flow()
    flow.hass.config_entries.async_entries = lambda domain: []
    known_app = credentials("airpet", "eu")["app_id"]
    result, errors = await flow._async_submit({
        "region": "eu", "country": "TW", CONF_USERNAME: "new@example.test", CONF_PASSWORD: "pw",
        "app_id": known_app, "server_url": "HTTPS://Apis.Example.test/",
    }, {})
    assert errors == {} and result["type"] == "create_entry"
    _, data, alternatives = flow.hass.async_add_executor_job.await_args.args
    assert alternatives == []
    assert data["base_url"] == "https://apis.example.test"
    assert data["app_id"] == known_app
    assert data["app_key"] == predefined_app_key("airpet", "eu")


@pytest.mark.parametrize(("field", "value", "error"), [
    ("server_url", "http://plain.example.test", "invalid_server_url"),
    ("server_url", "https://apis.example.test/user-service", "invalid_server_url"),
    ("app_id", "97001 0026", "invalid_app_id"),
])
async def test_invalid_advanced_values_are_rejected_before_any_login(field, value, error):
    flow = configured_flow()
    result, errors = await flow._async_submit({"region": "eu", "country": "DE", CONF_USERNAME: "new@example.test",
                                               CONF_PASSWORD: "pw", field: value}, {})
    assert result is None and errors == {field: error}
    flow.hass.async_add_executor_job.assert_not_awaited()


async def test_unknown_app_id_requires_its_own_signing_key():
    flow = configured_flow()
    flow.hass.config_entries.async_entries = lambda domain: []
    result, errors = await flow._async_submit({"region": "eu", "country": "DE", CONF_USERNAME: "new@example.test",
                                               CONF_PASSWORD: "pw", "app_id": "970010046"}, {})
    assert result is None and errors == {"app_key": "app_key_required"}


@pytest.mark.parametrize(("failure", "error"), [
    (UbpetAccountNotFoundError(400, {"code": 2004}), "account_not_found"),
    (UbpetAppRejectedError(400, {"code": 2013}), "app_rejected"),
    (UbpetAuthenticationError(400, {"code": 2002}), "invalid_auth"),
])
async def test_login_answers_get_their_own_form_errors(failure, error):
    flow = configured_flow()
    flow.hass.async_add_executor_job = AsyncMock(side_effect=failure)
    form = await flow.async_step_account({"region": "eu", "country": "DE", CONF_USERNAME: "new@example.test",
                                          CONF_PASSWORD: "pw"})
    assert form["errors"] == {"base": error}


async def test_typed_server_survives_reconfiguration_of_the_same_app():
    flow = configured_flow()
    flow.hass.config_entries.async_entries = lambda domain: []
    old = {"provider": "upet", "region": "eu", "app_key": "own-key", "app_id": "970010046", "product": "97001",
           "base_url": "https://apis.example.test", "account": "new@example.test"}
    result, errors = await flow._async_submit({"region": "eu", "country": "DE", CONF_USERNAME: "new@example.test",
                                               CONF_PASSWORD: "pw"}, old)
    assert errors == {}
    _, data, alternatives = flow.hass.async_add_executor_job.await_args.args
    assert (data["base_url"], data["app_id"], data["app_key"], alternatives) == (
        "https://apis.example.test", "970010046", "own-key", [])
