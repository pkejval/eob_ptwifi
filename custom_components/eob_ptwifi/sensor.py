"""Sensors."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import EobConfigEntry
from .coordinator import EobCoordinator
from .entity import EobEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: EobConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the external sensor temperature where a probe is connected."""
    async_add_entities(
        EobExternalTemperature(c)
        for c in entry.runtime_data.coordinators
        if c.data is not None and c.data.external_sensor_connected
    )


class EobExternalTemperature(EobEntity, SensorEntity):
    """Temperature of the external (floor/air) probe."""

    _attr_translation_key = "external_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: EobCoordinator) -> None:
        super().__init__(coordinator, "external_temperature")

    @property
    def available(self) -> bool:
        return super().available and not self.coordinator.data.external_sensor_error

    @property
    def native_value(self) -> float:
        return self.coordinator.data.external_temperature
