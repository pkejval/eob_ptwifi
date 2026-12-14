"""Data coordinator of one thermostat."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import EobDevice
from .const import DOMAIN
from .protocol import (
    DEFAULT_MAX_TEMP,
    DEFAULT_MIN_TEMP,
    GET_HOLIDAY,
    GET_OPENTHERM_DATA,
    GET_PROGRAM,
    GET_THERM_SETTINGS,
    PT_WIFI_MODELS,
    SET_HOLIDAY,
    SET_PROGRAM,
    SETTINGS,
    TUV_PROGRAM_ID,
    TUV_TYPES,
    Holiday,
    MessageKey,
    Program,
    ThermStatus,
    TuvProgram,
    encode_holiday,
    encode_program,
    encode_tuv_program,
    parse_holiday,
    parse_program,
    parse_therm_settings,
    parse_tuv_limits,
    parse_tuv_program,
)

if TYPE_CHECKING:
    from .client import EobConnection

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=60)
SETTINGS_REFRESH = 15 * 60  # seconds between re-reads of the slow-changing settings
WRITE_SETTLE = 1.0  # seconds the device needs before a written value can be read back


class EobCoordinator(DataUpdateCoordinator[ThermStatus]):
    """Polls the thermostat and applies status frames the device pushes."""

    conn: EobConnection

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, device: EobDevice
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {device.unique_id}",
            update_interval=SCAN_INTERVAL,
        )
        self.device = device
        self.settings: dict[str, float | bool] = {}
        self._settings_read_at = 0.0
        self.device_info = DeviceInfo(
            identifiers={(DOMAIN, str(device.unique_id))},
            name=device.name,
            manufacturer="Elektrobock",
            model=PT_WIFI_MODELS[device.device_type],
            sw_version=device.firmware,
        )

    @property
    def min_temp(self) -> float:
        return float(self.settings.get("min_temp", DEFAULT_MIN_TEMP))

    @property
    def max_temp(self) -> float:
        return float(self.settings.get("max_temp", DEFAULT_MAX_TEMP))

    def attach(self, conn: EobConnection) -> None:
        """Bind the MQTT connection (created after the coordinator)."""
        self.conn = conn

    def handle_push(self, key: MessageKey, payload: bytes) -> None:
        """Apply an unsolicited frame from the device."""
        if key == GET_THERM_SETTINGS and (status := parse_therm_settings(payload)):
            self.async_set_updated_data(status)

    # -- settings --------------------------------------------------------------

    async def async_read_setting(self, key: str) -> float | bool | None:
        """Read one setting from the device and cache it. None if it did not answer."""
        setting = SETTINGS[key]
        try:
            payload = await self.conn.async_request(setting.get)
        except (TimeoutError, ConnectionError):
            return None
        if not payload:
            return None
        self.settings[key] = value = setting.decode(payload[0])
        return value

    async def async_load_settings(self) -> None:
        """Read all settings; stops at the first timeout so a dead device is cheap."""
        for key in SETTINGS:
            if await self.async_read_setting(key) is None:
                return  # retried on the next poll
        self._settings_read_at = time.monotonic()

    async def async_write_setting(self, key: str, value: float | bool) -> None:
        """Write a setting and read it back to confirm."""
        setting = SETTINGS[key]
        try:
            await self.conn.async_send(setting.set, setting.encode(value))
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        except ConnectionError as err:
            raise HomeAssistantError(f"Cannot reach thermostat: {err}") from err
        await asyncio.sleep(WRITE_SETTLE)
        if await self.async_read_setting(key) != value:
            _LOGGER.warning("%s: %s was not accepted by the device", self.name, key)
            raise HomeAssistantError(f"The thermostat did not accept {key}={value}")
        self.async_update_listeners()

    # -- programs --------------------------------------------------------------

    async def async_get_program(self, program_id: int) -> Program | TuvProgram:
        """Read a weekly program (1-9) or the hot-water program (10)."""
        is_tuv = program_id == TUV_PROGRAM_ID
        if is_tuv and self.device.device_type not in TUV_TYPES:
            raise HomeAssistantError("This thermostat has no hot-water (OpenTherm) program")
        try:
            payload = await self.conn.async_request(GET_PROGRAM, bytes((program_id,)))
        except (TimeoutError, ConnectionError) as err:
            raise HomeAssistantError(f"No answer from thermostat: {err}") from err
        program = parse_tuv_program(payload) if is_tuv else parse_program(payload)
        if program is None or program.id != program_id:
            raise HomeAssistantError(f"Unexpected answer for program {program_id}")
        return program

    async def async_tuv_limits(self) -> tuple[float, float]:
        """Hot-water temperature limits reported by the boiler interface."""
        try:
            return parse_tuv_limits(await self.conn.async_request(GET_OPENTHERM_DATA))
        except (TimeoutError, ConnectionError):
            return parse_tuv_limits(b"")

    async def async_set_program(self, program: Program | TuvProgram) -> None:
        """Write a program and verify it by reading it back."""
        try:
            if isinstance(program, TuvProgram):
                payload = encode_tuv_program(program, *await self.async_tuv_limits())
            else:
                payload = encode_program(program)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        try:
            await self.conn.async_send(SET_PROGRAM, payload)
        except ConnectionError as err:
            raise HomeAssistantError(f"Cannot reach thermostat: {err}") from err
        await asyncio.sleep(WRITE_SETTLE)
        stored = await self.async_get_program(program.id)
        if stored.normalized() != program.normalized() or stored.name != program.name:
            raise HomeAssistantError("The thermostat did not store the program as sent")

    # -- holiday ---------------------------------------------------------------

    async def async_get_holiday(self) -> Holiday:
        """Read the holiday state."""
        try:
            payload = await self.conn.async_request(GET_HOLIDAY)
        except (TimeoutError, ConnectionError) as err:
            raise HomeAssistantError(f"No answer from thermostat: {err}") from err
        if (holiday := parse_holiday(payload)) is None:
            raise HomeAssistantError("Unexpected holiday answer")
        return holiday

    async def async_set_holiday(
        self, start: datetime, end: datetime, temperature: float, *, planned: bool
    ) -> None:
        """Plan (or cancel) a holiday and verify by reading it back."""
        current = await self.async_get_holiday()
        if current.planned is None and not planned:
            raise HomeAssistantError("This thermostat cannot cancel a planned holiday")
        flag = None if current.planned is None else planned
        try:
            payload = encode_holiday(start, end, temperature, flag)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        await self.conn.async_send(SET_HOLIDAY, payload)
        await asyncio.sleep(WRITE_SETTLE)
        stored = await self.async_get_holiday()
        if stored.planned is not None and stored.planned != planned:
            raise HomeAssistantError("The thermostat did not accept the holiday")
        await self.async_request_refresh()

    # -- polling ---------------------------------------------------------------

    async def _async_update_data(self) -> ThermStatus:
        try:
            payload = await self.conn.async_request(GET_THERM_SETTINGS)
        except (TimeoutError, ConnectionError) as err:
            raise UpdateFailed(f"No answer from thermostat: {err}") from err
        if (status := parse_therm_settings(payload)) is None:
            raise UpdateFailed(
                "Unsupported status layout (wireless BT722/BT725 variants are not supported)"
            )
        if time.monotonic() - self._settings_read_at > SETTINGS_REFRESH:
            await self.async_load_settings()
        return status
