"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import EobCoordinator


class EobEntity(CoordinatorEntity[EobCoordinator]):
    """Entity attached to a thermostat device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: EobCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.device.unique_id}_{key}"
        self._attr_device_info = coordinator.device_info
