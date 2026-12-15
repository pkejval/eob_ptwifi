"""Binary sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import EobConfigEntry
from .coordinator import EobCoordinator
from .entity import EobEntity
from .protocol import ThermStatus


@dataclass(frozen=True, kw_only=True)
class EobBinarySensorDescription(BinarySensorEntityDescription):
    """Binary sensor derived from the thermostat status."""

    value_fn: Callable[[ThermStatus], bool]


DESCRIPTIONS = (
    EobBinarySensorDescription(
        key="heating",
        translation_key="heating",
        device_class=BinarySensorDeviceClass.HEAT,
        value_fn=lambda s: s.output_on,
    ),
    EobBinarySensorDescription(
        key="freeze_protection",
        translation_key="freeze_protection",
        value_fn=lambda s: s.freeze_protection,
    ),
    EobBinarySensorDescription(
        key="early_start_active",
        translation_key="early_start_active",
        value_fn=lambda s: s.early_start,
    ),
    EobBinarySensorDescription(
        key="problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda s: s.temperature_error or s.external_sensor_error or s.signal_bad,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: EobConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add binary sensors for every thermostat."""
    async_add_entities(
        EobBinarySensor(c, d) for c in entry.runtime_data.coordinators for d in DESCRIPTIONS
    )


class EobBinarySensor(EobEntity, BinarySensorEntity):
    """Flag from the thermostat status."""

    entity_description: EobBinarySensorDescription

    def __init__(
        self, coordinator: EobCoordinator, description: EobBinarySensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.value_fn(self.coordinator.data)
