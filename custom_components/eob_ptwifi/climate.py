"""Thermostat entity."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import voluptuous as vol

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import EobConfigEntry
from .coordinator import EobCoordinator
from .entity import EobEntity
from .protocol import (
    DAYS,
    PROGRAM_IDS,
    TUV_PROGRAM_ID,
    SET_DESIRED_TEMP,
    SET_MODE,
    SLOTS_PER_DAY,
    TuvProgram,
    mode_payload,
    temp_to_byte,
)

# HVAC mode -> arguments of the device's mode message.
_MODE_ARGS = {
    HVACMode.OFF: {"auto": False, "off": True},
    HVACMode.HEAT: {"auto": False, "off": False},
    HVACMode.AUTO: {"auto": True, "off": False},
}


async def async_setup_entry(
    hass: HomeAssistant, entry: EobConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add one climate entity per thermostat and register its services."""
    async_add_entities(EobClimate(c) for c in entry.runtime_data.coordinators)

    platform = entity_platform.async_get_current_platform()
    program_id = vol.All(vol.Coerce(int), vol.In([*PROGRAM_IDS, TUV_PROGRAM_ID]))
    temperature = vol.All(vol.Coerce(float), vol.Range(0, 70))
    slot = vol.Any(
        # programs 1-9: switch point
        vol.Schema({vol.Required("time"): cv.time, vol.Required("temperature"): temperature}),
        # program 10 (hot water): heating window in whole hours
        vol.Schema(
            {
                vol.Required("start_hour"): vol.All(vol.Coerce(int), vol.Range(0, 23)),
                vol.Required("end_hour"): vol.All(vol.Coerce(int), vol.Range(1, 24)),
                vol.Required("temperature"): temperature,
            }
        ),
    )
    platform.async_register_entity_service(
        "get_program",
        {vol.Required("program"): program_id},
        "service_get_program",
        supports_response=SupportsResponse.ONLY,
    )
    platform.async_register_entity_service(
        "set_program",
        {
            vol.Required("program"): program_id,
            vol.Optional("name"): vol.All(cv.string, vol.Length(max=16)),
            **{
                vol.Optional(day): vol.All(
                    cv.ensure_list, [slot], vol.Length(max=SLOTS_PER_DAY)
                )
                for day in DAYS
            },
        },
        "service_set_program",
    )
    platform.async_register_entity_service(
        "get_holiday", {}, "service_get_holiday", supports_response=SupportsResponse.ONLY
    )
    platform.async_register_entity_service(
        "set_holiday",
        {
            vol.Required("start"): cv.datetime,
            vol.Required("end"): cv.datetime,
            vol.Required("temperature"): vol.All(vol.Coerce(float), vol.Range(0, 40)),
        },
        "service_set_holiday",
    )
    platform.async_register_entity_service(
        "cancel_holiday", {}, "service_cancel_holiday"
    )


def _local_naive(value: datetime) -> datetime:
    """The device keeps local wall-clock time."""
    return dt_util.as_local(value).replace(tzinfo=None) if value.tzinfo else value


class EobClimate(EobEntity, ClimateEntity):
    """EOB PT-WIFI thermostat."""

    _attr_name = None
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]

    def __init__(self, coordinator: EobCoordinator) -> None:
        super().__init__(coordinator, "climate")

    @property
    def supported_features(self) -> ClimateEntityFeature:
        # In AUTO the weekly program owns the target and in OFF there is none;
        # writing it would override the program, so only manual mode exposes it.
        features = ClimateEntityFeature.TURN_OFF | ClimateEntityFeature.TURN_ON
        if self.hvac_mode == HVACMode.HEAT:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        return features

    @property
    def min_temp(self) -> float:
        return self.coordinator.min_temp

    @property
    def max_temp(self) -> float:
        return self.coordinator.max_temp

    @property
    def current_temperature(self) -> float | None:
        data = self.coordinator.data
        return data.temperature if data else None

    @property
    def target_temperature(self) -> float | None:
        data = self.coordinator.data
        return data.target_temperature if data else None

    @property
    def hvac_mode(self) -> HVACMode | None:
        if not (data := self.coordinator.data):
            return None
        if data.off:
            return HVACMode.OFF
        return HVACMode.AUTO if data.auto else HVACMode.HEAT

    @property
    def hvac_action(self) -> HVACAction | None:
        if not (data := self.coordinator.data):
            return None
        if data.off:
            return HVACAction.OFF
        return HVACAction.HEATING if data.output_on else HVACAction.IDLE

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not (data := self.coordinator.data):
            return None
        return {
            "program": data.program_id,
            "holiday": data.holiday,
            "holiday_planned": data.holiday_planned,
            "summer_mode": data.summer_mode,
            "early_start": data.early_start,
            "geofence_active": data.geofence_active,
            "temporary_override": data.temporary_override,
        }

    async def async_set_temperature(self, **kwargs: Any) -> None:
        await self.coordinator.conn.async_send(
            SET_DESIRED_TEMP, bytes((temp_to_byte(kwargs[ATTR_TEMPERATURE]),))
        )
        await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self.coordinator.conn.async_send(
            SET_MODE, mode_payload(**_MODE_ARGS[hvac_mode])
        )
        await self.coordinator.async_request_refresh()

    # -- services --------------------------------------------------------------

    async def service_get_program(self, program: int) -> dict[str, Any]:
        """Return a weekly program (1-9) or the hot-water program (10)."""
        prog = await self.coordinator.async_get_program(program)
        if isinstance(prog, TuvProgram):
            days = {
                day: [
                    {"start_hour": s, "end_hour": e, "temperature": t}
                    for s, e, t in windows
                ]
                for day, windows in prog.normalized().items()
            }
        else:
            days = {
                day: [
                    {"time": f"{m // 60:02d}:{m % 60:02d}", "temperature": t}
                    for m, t in slots
                ]
                for day, slots in prog.normalized().items()
            }
        return {
            "program": prog.id,
            "type": "hot_water" if isinstance(prog, TuvProgram) else "heating",
            "name": prog.name,
            **days,
        }

    async def service_set_program(self, program: int, **fields: Any) -> None:
        """Change a program; days that are not given stay as they are."""
        current = await self.coordinator.async_get_program(program)
        if "name" in fields:
            current.name = fields.pop("name")
        is_tuv = isinstance(current, TuvProgram)
        for day, entries in fields.items():
            try:
                if is_tuv:
                    current.days[day] = [
                        (e["start_hour"], e["end_hour"], e["temperature"]) for e in entries
                    ]
                else:
                    current.days[day] = [
                        (e["time"].hour * 60 + e["time"].minute, e["temperature"])
                        for e in entries
                    ]
                    low, high = self.coordinator.min_temp, self.coordinator.max_temp
                    if any(not low <= t <= high for _, t in current.days[day]):
                        raise HomeAssistantError(
                            f"{day}: temperature must be between {low} and {high} °C"
                        )
            except KeyError as err:
                kind = "start_hour/end_hour/temperature" if is_tuv else "time/temperature"
                raise HomeAssistantError(
                    f"Program {program} entries need {kind} ({day}: missing {err})"
                ) from err
        await self.coordinator.async_set_program(current)

    async def service_get_holiday(self) -> dict[str, Any]:
        """Return the holiday state."""
        h = await self.coordinator.async_get_holiday()
        return {
            "start": h.start.isoformat() if h.start else None,
            "end": h.end.isoformat() if h.end else None,
            "temperature": h.temperature,
            "planned": h.planned,
            "active": h.active,
        }

    async def service_set_holiday(
        self, start: datetime, end: datetime, temperature: float
    ) -> None:
        """Plan a holiday."""
        await self.coordinator.async_set_holiday(
            _local_naive(start), _local_naive(end), temperature, planned=True
        )

    async def service_cancel_holiday(self) -> None:
        """Cancel a planned holiday (keeps the stored dates)."""
        h = await self.coordinator.async_get_holiday()
        if h.start is None or h.end is None:
            raise HomeAssistantError("No holiday is stored on the thermostat")
        await self.coordinator.async_set_holiday(
            h.start, h.end, h.temperature, planned=False
        )
