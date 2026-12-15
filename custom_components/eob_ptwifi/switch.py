"""On/off device settings."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import EobConfigEntry
from .coordinator import EobCoordinator
from .entity import EobEntity

SWITCHES = ("summer_mode", "keyboard_lock", "early_start")


async def async_setup_entry(
    hass: HomeAssistant, entry: EobConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the switches the thermostat answered for."""
    async_add_entities(
        EobSwitch(c, key)
        for c in entry.runtime_data.coordinators
        for key in SWITCHES
        if key in c.settings
    )


class EobSwitch(EobEntity, SwitchEntity):
    """A boolean thermostat setting."""

    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: EobCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        self._key = key
        self._attr_translation_key = key

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.settings.get(self._key)
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_write_setting(self._key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_write_setting(self._key, False)
