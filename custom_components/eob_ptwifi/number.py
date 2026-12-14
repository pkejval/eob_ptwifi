"""Numeric device settings."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import EobConfigEntry
from .coordinator import EobCoordinator
from .entity import EobEntity

# key -> (min, max, step, device class)
NUMBERS = {
    "min_temp": (0.0, 30.0, 0.5, NumberDeviceClass.TEMPERATURE),
    "max_temp": (10.0, 40.0, 0.5, NumberDeviceClass.TEMPERATURE),
    "hysteresis": (0.0, 5.0, 0.1, NumberDeviceClass.TEMPERATURE),
    "temp_correction": (-5.0, 5.0, 0.1, NumberDeviceClass.TEMPERATURE),
}


async def async_setup_entry(
    hass: HomeAssistant, entry: EobConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the settings the thermostat answered for."""
    async_add_entities(
        EobNumber(c, key)
        for c in entry.runtime_data.coordinators
        for key in NUMBERS
        if key in c.settings
    )


class EobNumber(EobEntity, NumberEntity):
    """A numeric thermostat setting."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: EobCoordinator, key: str) -> None:
        super().__init__(coordinator, key)
        self._key = key
        low, high, step, device_class = NUMBERS[key]
        self._attr_translation_key = key
        self._attr_native_min_value = low
        self._attr_native_max_value = high
        self._attr_native_step = step
        self._attr_device_class = device_class

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.settings.get(self._key)
        return None if value is None else float(value)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_write_setting(self._key, round(value, 1))
