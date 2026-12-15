"""EOB PT-WIFI wire protocol, reverse engineered from the vendor app (v16.0.7).

Pure Python, no Home Assistant imports, so it can be unit tested standalone.

Frame:  [type1, type2, len_hi, len_lo, payload...]
Over MQTT the frame is Base64-encoded (ASCII) for some device types.
A "get" request has type1 0x80 and the device answers with the same type bytes.
A "set" request has type1 0x00.
Temperatures are transferred in half degrees (value * 2).
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

BROKER_HOST = "mqtt.elbock.cz"
BROKER_PORT = 8883

# ElbockDeviceType values that use the "PTWIFI" topic family -> model name.
PT_WIFI_MODELS: dict[int, str] = {
    0: "PT32-WiFi",
    2: "BPT725",
    6: "BT52W-OPT",
    10: "PT59",
    14: "PT14",
    15: "BT715",
    17: "BT725 WiFi",
    18: "BT722",
    20: "PT14 WiFi",
}
# Device types whose MQTT payload is Base64 encoded.
_BASE64_TYPES = frozenset({0, 2, 6, 10, 14})

MessageKey = tuple[int, int]

GET_THERM_SETTINGS: MessageKey = (0x80, 2)
SET_MODE: MessageKey = (0x00, 23)
SET_DESIRED_TEMP: MessageKey = (0x00, 27)
GET_PROGRAM: MessageKey = (0x80, 13)
SET_PROGRAM: MessageKey = (0x00, 13)
SET_PROGRAM_ID: MessageKey = (0x00, 22)
GET_HOLIDAY: MessageKey = (0x80, 14)
SET_HOLIDAY: MessageKey = (0x00, 14)

DEFAULT_MIN_TEMP = 5.0
DEFAULT_MAX_TEMP = 35.0


def is_supported_type(device_type: int) -> bool:
    """Return True if this device type speaks the PTWIFI protocol."""
    return device_type in PT_WIFI_MODELS


def mqtt_login(unique_id: int) -> str:
    """MQTT user name of a device."""
    return f"PTWIFI_{unique_id:06d}"


def publish_topic(unique_id: int) -> str:
    """Topic we publish requests to (device inbox)."""
    return f"PTWIFI/I/{unique_id:06d}"


def subscribe_topic(unique_id: int) -> str:
    """Topic the device answers on (device outbox)."""
    return f"PTWIFI/O/{unique_id:06d}"


def temp_to_byte(temp: float) -> int:
    """Encode a temperature as half degrees."""
    value = round(temp * 2)
    if not 0 <= value <= 255:
        raise ValueError(f"temperature {temp} out of range")
    return value


def temp_from_byte(value: int) -> float:
    """Decode half degrees."""
    return value / 2


def build_frame(key: MessageKey, payload: bytes = b"", device_type: int = 0) -> bytes:
    """Build the bytes to publish for a message."""
    frame = bytes((key[0], key[1], len(payload) >> 8, len(payload) & 0xFF)) + payload
    if device_type in _BASE64_TYPES:
        return base64.b64encode(frame)
    return frame


def parse_frame(raw: bytes, device_type: int = 0) -> tuple[MessageKey, bytes] | None:
    """Parse a received MQTT payload into (type bytes, payload), or None if malformed."""
    if device_type in _BASE64_TYPES:
        try:
            raw = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            return None
    if len(raw) < 4:
        return None
    return (raw[0], raw[1]), raw[4:]


def mode_payload(*, auto: bool, off: bool) -> bytes:
    """Payload of the SET_MODE message: bit0 = auto, bit2 = off."""
    return bytes(((1 if auto else 0) | (4 if off else 0),))


@dataclass(frozen=True, slots=True)
class ThermStatus:
    """Decoded GET_THERM_SETTINGS answer of a standard thermostat."""

    temperature: float
    external_temperature: float
    target_temperature: float
    program_id: int
    auto: bool
    off: bool
    holiday: bool
    holiday_planned: bool
    output_on: bool
    freeze_protection: bool
    summer_mode: bool
    early_start: bool
    geofence_active: bool
    temporary_override: bool
    signal_bad: bool
    temperature_error: bool
    external_sensor_error: bool
    external_sensor_connected: bool


def _bit(value: int, bit: int) -> bool:
    return bool(value >> bit & 1)


def parse_therm_settings(p: bytes) -> ThermStatus | None:
    """Decode the answer to GET_THERM_SETTINGS.

    Returns None for payloads that are too short or belong to the wireless
    BT722/BT725 variants (first byte 0xFF), which use a different layout.
    """
    if len(p) < 8 or p[0] == 0xFF:
        return None
    temperature = p[0] + (p[2] & 0x0F) / 10
    if _bit(p[4], 7):
        temperature = -temperature
    return ThermStatus(
        temperature=temperature,
        external_temperature=p[1] + (p[2] >> 4) / 10,
        target_temperature=temp_from_byte(p[5]),
        program_id=p[3],
        auto=_bit(p[4], 0),
        holiday=_bit(p[4], 1),
        off=_bit(p[6], 2),
        signal_bad=_bit(p[6], 1),
        freeze_protection=_bit(p[6], 3),
        external_sensor_error=_bit(p[6], 5),
        output_on=_bit(p[6], 6),
        temperature_error=_bit(p[6], 7),
        holiday_planned=_bit(p[7], 0),
        summer_mode=_bit(p[7], 1),
        early_start=_bit(p[7], 2),
        geofence_active=_bit(p[7], 6),
        temporary_override=_bit(p[7], 7),
        external_sensor_connected=len(p) > 9 and _bit(p[9], 4),
    )


# --------------------------------------------------------------------------
# Device settings (single-byte values read and written with get/set pairs)
# --------------------------------------------------------------------------


def _bool_to_byte(value: bool) -> bytes:
    return bytes((65 if value else 78,))  # 'A' / 'N'


@dataclass(frozen=True, slots=True)
class Setting:
    """A single-byte device setting."""

    key: str
    get: MessageKey
    set: MessageKey
    decode: Callable[[int], float | bool]
    encode: Callable[[float | bool], bytes]


SETTINGS: dict[str, Setting] = {
    s.key: s
    for s in (
        Setting(
            "min_temp", (205, 73), (77, 73),
            temp_from_byte, lambda v: bytes((temp_to_byte(v),)),
        ),
        Setting(
            "max_temp", (205, 88), (77, 88),
            temp_from_byte, lambda v: bytes((temp_to_byte(v),)),
        ),
        Setting(  # 0 = hysteresis regulation unused
            "hysteresis", (200, 83), (72, 83),
            lambda b: b / 10, lambda v: bytes((round(v * 10),)),
        ),
        Setting(
            "temp_correction", (203, 84), (75, 84),
            lambda b: (b - 100) / 10, lambda v: bytes((100 + round(v * 10),)),
        ),
        Setting(
            "summer_mode", (204, 82), (76, 82),
            lambda b: b == 65, _bool_to_byte,
        ),
        Setting(
            "keyboard_lock", (204, 75), (76, 75),
            lambda b: b == 65, _bool_to_byte,
        ),
        Setting(  # unlike the others: 1 / 0, not 'A' / 'N'
            "early_start", (208, 90), (80, 90),
            lambda b: b == 1, lambda v: bytes((1 if v else 0,)),
        ),
    )
}


# --------------------------------------------------------------------------
# Weekly programs
# --------------------------------------------------------------------------

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
PROGRAM_IDS = range(1, 10)  # 1-9 temperature programs
TUV_PROGRAM_ID = 10  # hot-water (TUV) program, only on OpenTherm models
TUV_TYPES = frozenset({6, 10})  # BT52W-OPT, PT59
TUV_SLOTS_PER_DAY = 3
DEFAULT_TUV_MIN_TEMP = 10.0
DEFAULT_TUV_MAX_TEMP = 65.0
GET_OPENTHERM_DATA: MessageKey = (0x80, 54)
SLOTS_PER_DAY = 6
PROGRAM_LENGTH = 102
_PAD_TEMP = 20.0

# One slot: (minutes since midnight, temperature). Times are in 10 minute steps.
Slot = tuple[int, float]


@dataclass(slots=True)
class Program:
    """A temperature program: up to 6 (time, temperature) switch points per day."""

    id: int
    name: str
    days: dict[str, list[Slot]] = field(default_factory=dict)

    def normalized(self) -> dict[str, list[Slot]]:
        """Days in order, slots sorted, missing days empty."""
        return {d: sorted(self.days.get(d, [])) for d in DAYS}


def encode_program(program: Program) -> bytes:
    """Encode a program into the 102-byte device payload.

    Raises ValueError for out-of-range data.
    """
    if program.id not in PROGRAM_IDS:
        raise ValueError(f"program id {program.id} not in 1-9")
    out = bytearray(PROGRAM_LENGTH)
    out[0] = program.id
    pos = 1
    for day in DAYS:
        slots = sorted(program.days.get(day, []))
        if len(slots) > SLOTS_PER_DAY:
            raise ValueError(f"{day}: at most {SLOTS_PER_DAY} time slots")
        for i in range(SLOTS_PER_DAY):
            if i < len(slots):
                minutes, temp = slots[i]
                if minutes % 10 or not 0 <= minutes < 24 * 60:
                    raise ValueError(f"{day}: time must be in 10 minute steps")
                out[pos] = minutes // 60 * 8 + minutes % 60 // 10
                out[pos + 1] = temp_to_byte(temp)
            else:
                out[pos + 1] = temp_to_byte(_PAD_TEMP)
            pos += 2
    out[85] = 0  # temperature program
    name = program.name.encode("utf-8")[:PROGRAM_LENGTH - 86]
    out[86 : 86 + len(name)] = name
    return bytes(out)


def parse_program(payload: bytes) -> Program | None:
    """Decode a 102-byte program answer; None if malformed or not a temperature program."""
    if len(payload) != PROGRAM_LENGTH or payload[85] != 0:
        return None
    days: dict[str, list[Slot]] = {}
    pos = 1
    for day in DAYS:
        slots: list[Slot] = []
        for i in range(SLOTS_PER_DAY):
            raw, temp = payload[pos], payload[pos + 1]
            pos += 2
            # Unused slots are written as 00:00; only the first slot may be midnight.
            if raw == 0 and i > 0:
                continue
            slots.append((raw // 8 * 60 + raw % 8 * 10, temp_from_byte(temp)))
        days[day] = slots
    name = payload[86:].split(b"\0")[0].decode("utf-8", errors="replace").strip()
    return Program(payload[0], name, days)


# --------------------------------------------------------------------------
# Holiday
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Holiday:
    """Decoded GET_HOLIDAY answer."""

    start: datetime | None
    end: datetime | None
    temperature: float
    planned: bool | None  # None if the device does not report the flag
    active: bool | None


def _read_datetime(raw: bytes) -> datetime | None:
    if raw[0] == 0xFF:
        return None
    try:
        return datetime(2000 + raw[0], raw[1], raw[2], raw[3], raw[4])
    except ValueError:
        return None


def parse_holiday(p: bytes) -> Holiday | None:
    """Decode the holiday answer (11 bytes, or 12 when the device has the flags byte)."""
    if len(p) < 11:
        return None
    flags = p[11] if len(p) > 11 else None
    return Holiday(
        start=_read_datetime(p[0:5]),
        end=_read_datetime(p[5:10]),
        temperature=temp_from_byte(p[10]),
        planned=None if flags is None else _bit(flags, 0),
        active=None if flags is None else _bit(flags, 1),
    )


def encode_holiday(
    start: datetime, end: datetime, temperature: float, planned: bool | None
) -> bytes:
    """Encode SET_HOLIDAY; `planned` is omitted for devices without the flags byte."""
    if end <= start:
        raise ValueError("holiday end must be after its start")
    data = bytearray()
    for moment in (start, end):
        data += bytes((moment.year % 100, moment.month, moment.day, moment.hour, moment.minute))
    data.append(temp_to_byte(temperature))
    if planned is not None:
        data.append(1 if planned else 0)
    return bytes(data)


# --------------------------------------------------------------------------
# Hot-water (TUV) program: up to 3 heating windows per day
# --------------------------------------------------------------------------

# One window: (start hour, end hour, temperature); whole hours 0-24.
TuvWindow = tuple[int, int, float]


@dataclass(slots=True)
class TuvProgram:
    """Hot-water program (id 10): up to 3 (start hour, end hour, temperature) windows per day."""

    id: int
    name: str
    days: dict[str, list[TuvWindow]] = field(default_factory=dict)

    def normalized(self) -> dict[str, list[TuvWindow]]:
        """Days in order, windows sorted, missing days empty."""
        return {d: sorted(self.days.get(d, [])) for d in DAYS}


def parse_tuv_limits(openherm_payload: bytes) -> tuple[float, float]:
    """Hot-water temperature limits from the OpenTherm data answer (defaults if absent)."""
    if len(openherm_payload) > 14 and 0 < openherm_payload[13] < openherm_payload[14]:
        return temp_from_byte(openherm_payload[13]), temp_from_byte(openherm_payload[14])
    return DEFAULT_TUV_MIN_TEMP, DEFAULT_TUV_MAX_TEMP


def encode_tuv_program(
    program: TuvProgram,
    min_temp: float = DEFAULT_TUV_MIN_TEMP,
    max_temp: float = DEFAULT_TUV_MAX_TEMP,
) -> bytes:
    """Encode the hot-water program into the 102-byte payload.

    Raises ValueError for windows the thermostat cannot represent.
    """
    if program.id != TUV_PROGRAM_ID:
        raise ValueError(f"hot-water program id must be {TUV_PROGRAM_ID}")
    out = bytearray(PROGRAM_LENGTH)
    out[0] = program.id
    pos = 1
    for day in DAYS:
        windows = sorted(program.days.get(day, []))
        if len(windows) > TUV_SLOTS_PER_DAY:
            raise ValueError(f"{day}: at most {TUV_SLOTS_PER_DAY} windows")
        previous_end = 0
        for start, end, temp in windows:
            if not 0 <= start < end <= 24:
                raise ValueError(f"{day}: need 0 <= start hour < end hour <= 24")
            if start < previous_end:
                raise ValueError(f"{day}: windows overlap")
            if not min_temp <= temp <= max_temp:
                raise ValueError(f"{day}: temperature must be {min_temp}-{max_temp}")
            previous_end = end
        for i in range(TUV_SLOTS_PER_DAY):
            if i < len(windows):
                start, end, temp = windows[i]
                out[pos], out[pos + 1], out[pos + 2] = start, temp_to_byte(temp), end
            else:
                out[pos + 1] = temp_to_byte(_PAD_TEMP)
            pos += 4
    out[85] = 2  # hot-water program
    name = program.name.encode("utf-8")[: PROGRAM_LENGTH - 86]
    out[86 : 86 + len(name)] = name
    return bytes(out)


def parse_tuv_program(payload: bytes) -> TuvProgram | None:
    """Decode a hot-water program answer; None if malformed or of another type."""
    if len(payload) != PROGRAM_LENGTH or payload[85] != 2:
        return None
    days: dict[str, list[TuvWindow]] = {}
    pos = 1
    for day in DAYS:
        windows: list[TuvWindow] = []
        for _ in range(TUV_SLOTS_PER_DAY):
            start, temp, end = payload[pos], payload[pos + 1], payload[pos + 2]
            pos += 4
            if start != end:  # equal start and end marks an unused window
                windows.append((start, end, temp_from_byte(temp)))
        days[day] = windows
    name = payload[86:].split(b"\0")[0].decode("utf-8", errors="replace").strip()
    return TuvProgram(payload[0], name, days)

