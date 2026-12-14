"""Active weekly program."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import EobConfigEntry
from .coordinator import EobCoordinator
from .entity import EobEntity
from .protocol import PROGRAM_IDS, SET_PROGRAM_ID


async def async_setup_entry(
    hass: HomeAssistant, entry: EobConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add a program selector per thermostat."""
    async_add_entities(EobProgramSelect(c) for c in entry.runtime_data.coordinators)


class EobProgramSelect(EobEntity, SelectEntity):
    """Choose which weekly program (1-9) the thermostat follows in Auto mode."""

    _attr_translation_key = "program"
    _attr_options = [str(i) for i in PROGRAM_IDS]

    def __init__(self, coordinator: EobCoordinator) -> None:
        super().__init__(coordinator, "program")

    @property
    def current_option(self) -> str | None:
        data = self.coordinator.data
        if data is None or data.program_id not in PROGRAM_IDS:
            return None
        return str(data.program_id)

    async def async_select_option(self, option: str) -> None:
        try:
            await self.coordinator.conn.async_send(SET_PROGRAM_ID, bytes((int(option),)))
        except ConnectionError as err:
            raise HomeAssistantError(f"Cannot reach thermostat: {err}") from err
        await self.coordinator.async_request_refresh()
