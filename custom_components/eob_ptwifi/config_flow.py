"""Config flow: cloud login plus pinning of the broker certificate."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import EobApiError, EobAuthError, async_get_devices, async_login
from .client import async_fetch_fingerprint
from .const import CONF_FINGERPRINT, DOMAIN

CREDENTIALS = {vol.Required(CONF_USERNAME): str, vol.Required(CONF_PASSWORD): str}


class EobConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up an Elektrobock account."""

    VERSION = 1

    async def _async_validate(self, username: str, password: str) -> tuple[str, str | None]:
        """Return (fingerprint, error key). The fingerprint is empty on error."""
        session = async_get_clientsession(self.hass)
        try:
            user_id, token = await async_login(session, username, password)
            devices = await async_get_devices(session, user_id, token)
        except EobAuthError:
            return "", "invalid_auth"
        except EobApiError:
            return "", "cannot_connect"
        if not devices:
            return "", "no_devices"
        try:
            return await async_fetch_fingerprint(), None
        except (OSError, TimeoutError):
            return "", "cannot_connect"

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()
            fingerprint, error = await self._async_validate(
                username, user_input[CONF_PASSWORD]
            )
            if error is None:
                return self.async_create_entry(
                    title=username,
                    data={
                        CONF_USERNAME: username,
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_FINGERPRINT: fingerprint,
                    },
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(CREDENTIALS), errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-enter the password; this also re-pins the broker certificate."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            fingerprint, error = await self._async_validate(
                entry.data[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry,
                    data_updates={
                        CONF_PASSWORD: user_input[CONF_PASSWORD],
                        CONF_FINGERPRINT: fingerprint,
                    },
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )
