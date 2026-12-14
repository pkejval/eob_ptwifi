"""EOB PT-WIFI (Elektrobock) thermostats."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .api import EobApiError, EobAuthError, async_get_devices, async_login
from .client import EobConnection, EobPinError
from .const import CONF_FINGERPRINT, DOMAIN
from .coordinator import EobCoordinator

PLATFORMS = [
    Platform.CLIMATE,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SWITCH,
    Platform.SELECT,
]


@dataclass
class EobData:
    """Runtime objects of a config entry."""

    coordinators: list[EobCoordinator]


type EobConfigEntry = ConfigEntry[EobData]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CARD_URL = f"/{DOMAIN}/eob-ptwifi-program-card.js"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the program editor card and load it in every dashboard."""
    card = Path(__file__).parent / "frontend" / "eob-ptwifi-program-card.js"
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(card), cache_headers=False)]
    )
    version = (await async_get_integration(hass, DOMAIN)).version
    add_extra_js_url(hass, f"{CARD_URL}?v={version}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: EobConfigEntry) -> bool:
    """Log in to the cloud, connect every thermostat and set up the platforms."""
    session = async_get_clientsession(hass)
    try:
        user_id, token = await async_login(
            session, entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD]
        )
        devices = await async_get_devices(session, user_id, token)
    except EobAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except EobApiError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinators: list[EobCoordinator] = []
    try:
        for device in devices:
            coordinator = EobCoordinator(hass, entry, device)
            conn = EobConnection(
                hass, device, entry.data[CONF_FINGERPRINT], coordinator.handle_push
            )
            coordinator.attach(conn)
            coordinators.append(coordinator)
            await conn.async_connect()
    except (EobAuthError, EobPinError) as err:
        await _async_disconnect(coordinators)
        raise ConfigEntryAuthFailed(str(err)) from err
    except ConnectionError as err:
        await _async_disconnect(coordinators)
        raise ConfigEntryNotReady(str(err)) from err

    for coordinator in coordinators:
        # A thermostat that is offline must not block the others.
        await coordinator.async_load_settings()
        await coordinator.async_refresh()

    entry.runtime_data = EobData(coordinators)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EobConfigEntry) -> bool:
    """Unload platforms and close the MQTT sessions."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await _async_disconnect(entry.runtime_data.coordinators)
    return unloaded


async def _async_disconnect(coordinators: list[EobCoordinator]) -> None:
    for coordinator in coordinators:
        await coordinator.conn.async_disconnect()
