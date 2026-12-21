"""Set up independent provider accounts with explicit server selection."""

from __future__ import annotations

import re
import uuid
from urllib.parse import urlsplit

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .account_setup import connect
from .api import UbpetApiError
from .app_credentials import reusable_app_key
from .cloud_http import UbpetAccountNotFoundError, UbpetAppRejectedError
from .const import (
    CONF_APP_ID,
    CONF_AREA_CODE,
    CONF_COUNTRY,
    CONF_LEGACY_ENTRY_ID,
    CONF_PROVIDER,
    CONF_REGION,
    CONF_SERVER_URL,
    DEFAULT_RECORDS_PER_FETCH,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    LEGACY_DOMAIN,
    OPT_MQTT_ENABLED,
    OPT_RECORDS_PER_FETCH,
    OPT_SCAN_INTERVAL,
)
from .legacy import adoptable_entries, entry_data_from_legacy
from .providers import (
    BASIS_COUNTRY,
    BASIS_TIMEZONE,
    PROVIDERS,
    account_unique_id,
    alternative_app_profiles,
    credentials,
    endpoint,
    infer_provider,
    infer_region,
    predefined_app_key,
    predefined_key_for_app_id,
    suggest_region_with_basis,
)

_APP_ID = re.compile(r"[0-9A-Za-z_-]{1,64}")


def _normalize_country(value) -> str:
    country = str(value).strip().upper()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        raise ValueError("Country is required")
    return country


def _normalize_server_url(value) -> str | None:
    """Return ``https://host[:port]`` for a typed server, ``None`` for an empty field."""
    text = str(value or "").strip()
    if not text:
        return None
    url = urlsplit(text if "://" in text else "https://" + text)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.query or url.fragment or url.path not in ("", "/")):
        raise ValueError("Invalid server URL")
    return f"https://{url.hostname.lower()}" + (f":{url.port}" if url.port else "")


class UbpetConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 2

    def __init__(self):
        self._provider = "upet"
        self._existing = None

    async def async_step_user(self, user_input=None):
        if adoptable_entries(self.hass):
            return self.async_show_menu(step_id="user", menu_options=["migrate", "provider"])
        return await self.async_step_provider()

    async def async_step_migrate(self, user_input=None):
        legacy = adoptable_entries(self.hass)[0]
        if legacy.state is ConfigEntryState.LOADED:
            return self.async_abort(reason="legacy_still_installed")
        if user_input is None:
            return self.async_show_form(
                step_id="migrate",
                description_placeholders={"title": legacy.title, "count": str(len(adoptable_entries(self.hass)))},
            )
        data = entry_data_from_legacy(legacy)
        await self.async_set_unique_id(account_unique_id(data))
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=legacy.title, data=data)

    async def async_step_provider(self, user_input=None):
        if user_input:
            self._provider = user_input[CONF_PROVIDER]
            return await self.async_step_account()
        return self.async_show_form(
            step_id="provider",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROVIDER, default=self._provider): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[{"value": key, "label": p.label} for key, p in PROVIDERS.items()],
                            mode=selector.SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
        )

    async def async_step_account(self, user_input=None):
        errors = {}
        old = dict(self._existing.data) if self._existing else {}
        profile = PROVIDERS[self._provider]
        country = old.get(CONF_COUNTRY) or self.hass.config.country
        suggestion, basis = suggest_region_with_basis(country, self.hass.config.time_zone)
        proposed = old.get(CONF_REGION) or suggestion
        region = proposed if proposed in profile.regions else profile.regions[0]
        if user_input:
            try:
                result, errors = await self._async_submit(user_input, old)
                if result:
                    return result
            except (ValueError, KeyError):
                errors["base"] = "invalid_input"
            except UbpetAccountNotFoundError:
                errors["base"] = "account_not_found"
            except UbpetAppRejectedError:
                errors["base"] = "app_rejected"
            except UbpetApiError as err:
                errors["base"] = "invalid_auth" if err.status in (200, 400, 401, 403) else "cannot_connect"
            except OSError:
                errors["base"] = "cannot_connect"
        values = user_input or old
        fields = {
            vol.Required(CONF_REGION, default=values.get(CONF_REGION, region)): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(profile.regions),
                    translation_key=CONF_REGION,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_COUNTRY,
                **({"default": values.get(CONF_COUNTRY, country)} if values.get(CONF_COUNTRY, country) else {}),
            ): (selector.CountrySelector() if hasattr(selector, "CountrySelector") else selector.TextSelector()),
            vol.Required(CONF_USERNAME, default=values.get(CONF_USERNAME, old.get("account", ""))): str,
            vol.Required(CONF_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
        }
        display_region = values.get(CONF_REGION, region)
        if display_region not in profile.regions:
            display_region = region
        app, same_app = self._app_profile(old, display_region)
        saved_key = self._saved_app_key(endpoint(self._provider, display_region), app)
        has_saved_key = bool(same_app and old.get("app_key")) or saved_key is not None
        has_key = has_saved_key or bool(self._automatic_app_key(display_region, app))
        show_advanced_options = bool(self.context.get("show_advanced_options"))
        if show_advanced_options or not has_saved_key:
            key_field = vol.Optional if has_key else vol.Required
            fields[key_field("app_key")] = selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            )
        # Home Assistant removed the user-profile Advanced Mode gate in 2026.6.
        # Keep custom app settings available directly in the account form.
        fields[vol.Optional(CONF_APP_ID, default=values.get(CONF_APP_ID, ""))] = str
        fields[
            vol.Optional(CONF_SERVER_URL, default=values.get(CONF_SERVER_URL, ""))
        ] = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.URL))
        fields[vol.Optional(CONF_AREA_CODE, default=values.get(CONF_AREA_CODE, ""))] = str
        return self.async_show_form(
            step_id="account",
            data_schema=vol.Schema(fields),
            errors=errors,
            description_placeholders={
                "provider": profile.label,
                "suggestion": _describe_suggestion(suggestion, basis, country, self.hass.config.time_zone),
            },
        )

    async def _async_submit(self, user_input, old):
        """Validate the account form. Returns ``(flow_result, errors)``; exactly one of them is set."""
        profile = PROVIDERS[self._provider]
        country = _normalize_country(user_input[CONF_COUNTRY])
        account = str(user_input[CONF_USERNAME]).strip()
        password = user_input[CONF_PASSWORD]
        if not account or not password:
            raise ValueError("Account and password are required")
        selected_region = user_input[CONF_REGION]
        app, same_app = self._app_profile(old, selected_region)
        custom_app_id = str(user_input.get(CONF_APP_ID) or "").strip()
        if custom_app_id and not _APP_ID.fullmatch(custom_app_id):
            return None, {CONF_APP_ID: "invalid_app_id"}
        try:
            custom_server = _normalize_server_url(user_input.get(CONF_SERVER_URL))
        except ValueError:
            return None, {CONF_SERVER_URL: "invalid_server_url"}
        if custom_app_id:
            app = {**app, "app_id": custom_app_id}
        is_custom_app = app["app_id"] != credentials(self._provider, selected_region)["app_id"]
        base_url = custom_server or self._saved_custom_server(old, same_app, selected_region)
        base_url = base_url or endpoint(self._provider, selected_region)
        typed_key = str(user_input.get("app_key") or "").strip()
        signing_key = typed_key
        if not signing_key and same_app and app["app_id"] == old.get("app_id"):
            signing_key = old.get("app_key")
        if not signing_key:
            signing_key = self._automatic_app_key(selected_region, app, base_url)
        if not signing_key:
            return None, {"app_key": "app_key_required"}
        # Only a plain provider profile searches the server's other app profiles.
        explicit = bool(custom_app_id or custom_server or typed_key)
        standard = app == credentials(self._provider, selected_region)
        alternatives = [] if explicit or not standard else alternative_app_profiles(self._provider, selected_region)
        data = {
            **app,
            "app_key": signing_key,
            CONF_PROVIDER: self._provider,
            CONF_REGION: selected_region,
            CONF_COUNTRY: country,
            # Custom app profiles can use a different areaCode convention. Keep
            # it editable there; FurryTail's legacy app works with an empty value.
            CONF_AREA_CODE: user_input.get(CONF_AREA_CODE, "") if is_custom_app else country,
            "account": account,
            "password": password,
            "base_url": base_url,
            "device_id": old.get("device_id") or uuid.uuid4().hex,
            **({CONF_LEGACY_ENTRY_ID: old[CONF_LEGACY_ENTRY_ID]} if old.get(CONF_LEGACY_ENTRY_ID) else {}),
        }
        if self._is_duplicate(data):
            return self.async_abort(reason="already_configured"), {}
        data, devices = await self.hass.async_add_executor_job(connect, data, alternatives)
        identity = account_unique_id(data)
        if self._is_duplicate(data):
            return self.async_abort(reason="already_configured"), {}
        if not self._existing:
            await self.async_set_unique_id(identity)
            self._abort_if_unique_id_configured()
            title = f"{profile.label} | {selected_region.upper()} | {account}"
            return self.async_create_entry(title=title, data=data), {}
        if error := self._reconfigure_conflict(devices, account, old):
            return None, {"base": error}
        self.hass.config_entries.async_update_entry(self._existing, data=data, unique_id=identity)
        await self.hass.config_entries.async_reload(self._existing.entry_id)
        reason = "reauth_successful" if self.context.get("source") == "reauth" else "reconfigure_successful"
        return self.async_abort(reason=reason), {}

    def _is_duplicate(self, data) -> bool:
        identity = account_unique_id(data)
        own_id = self._existing.entry_id if self._existing else None
        return any(
            entry.entry_id != own_id and account_unique_id(dict(entry.data)) == identity
            for entry in self._async_current_entries()
        )

    def _saved_custom_server(self, old, same_app, region) -> str | None:
        """A server typed in an earlier setup stays in use until it is replaced."""
        saved = old.get("base_url")
        if same_app and saved and saved.rstrip("/") != endpoint(self._provider, region).rstrip("/"):
            return saved
        return None

    def _app_profile(self, old, region):
        app = credentials(self._provider, region)
        saved_region = old.get(CONF_REGION) or infer_region(old)
        same_app = bool(old) and self._provider == old.get(CONF_PROVIDER, infer_provider(old)) and region == saved_region
        if same_app:
            app = {key: old.get(key, value) for key, value in app.items()}
        return app, same_app

    def _saved_app_key(self, base_url, app):
        # Read configuration data only; the removed integration's Python is never loaded.
        saved = [entry.data for domain in (DOMAIN, LEGACY_DOMAIN)
                 for entry in self.hass.config_entries.async_entries(domain)]
        return reusable_app_key({"base_url": base_url, **app}, saved)

    def _automatic_app_key(self, region, app, base_url=None):
        saved = self._saved_app_key(base_url or endpoint(self._provider, region), app)
        if saved is not None:
            return saved
        if app == credentials(self._provider, region):
            return predefined_app_key(self._provider, region)
        # A known app ID keeps its published key, even when paired with a typed server.
        if app.get("product") == credentials(self._provider, region)["product"]:
            return predefined_key_for_app_id(app["app_id"])
        return None

    def _reconfigure_conflict(self, devices, account, old) -> str | None:
        coordinator = self.hass.data.get(DOMAIN, {}).get(self._existing.entry_id)
        known = set((coordinator.data or {}).get("devices", {})) if coordinator else set()
        if known - {d.get("serialNumber") for d in devices}:
            return "missing_devices"
        if account.casefold() != old["account"].strip().casefold():
            return "account_changed"
        return None

    async def async_step_reconfigure(self, user_input=None):
        self._existing = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        self._provider = self._existing.data.get(CONF_PROVIDER, infer_provider(dict(self._existing.data)))
        return await self.async_step_account(user_input)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reconfigure()

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return UbpetOptionsFlow(config_entry)


def _describe_suggestion(region: str, basis: str, country: str | None, time_zone: str | None) -> str:
    """Language-neutral hint such as ``EU · DE`` that tells how reliable the pre-selection is."""
    source = {BASIS_COUNTRY: country, BASIS_TIMEZONE: time_zone}.get(basis)
    return f"{region.upper()} · {source}" if source else region.upper()


class UbpetOptionsFlow(config_entries.OptionsFlow):
    def __init__(self, entry):
        self._entry = entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)
        options = self._entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(OPT_SCAN_INTERVAL, default=options.get(OPT_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)): (
                        vol.All(vol.Coerce(int), vol.Range(min=60, max=3600))
                    ),
                    vol.Required(
                        OPT_RECORDS_PER_FETCH, default=options.get(OPT_RECORDS_PER_FETCH, DEFAULT_RECORDS_PER_FETCH)
                    ): vol.All(vol.Coerce(int), vol.Range(min=20, max=200)),
                    vol.Required(OPT_MQTT_ENABLED, default=options.get(OPT_MQTT_ENABLED, True)): bool,
                }
            ),
        )
