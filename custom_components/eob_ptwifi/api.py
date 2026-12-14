"""Elektrobock cloud REST API: login and device list."""

from __future__ import annotations

from dataclasses import dataclass

import aiohttp

from .protocol import is_supported_type

BASE_URL = "https://data.elektrobock.cz"
USER_NOT_VERIFIED = 455
_TIMEOUT = aiohttp.ClientTimeout(total=20)


class EobApiError(Exception):
    """Cloud API unreachable or answered unexpectedly."""


class EobAuthError(Exception):
    """Credentials rejected (or e-mail not verified yet)."""


@dataclass(frozen=True, slots=True)
class EobDevice:
    """A thermostat paired with the account."""

    unique_id: int
    device_type: int
    name: str
    mqtt_password: str
    firmware: str | None


def _lower(data: dict) -> dict:
    return {str(k).lower(): v for k, v in data.items()}


async def async_login(
    session: aiohttp.ClientSession, username: str, password: str
) -> tuple[int, str]:
    """Log in and return (user id, JWT)."""
    try:
        async with session.post(
            f"{BASE_URL}/api/Auth/login",
            json={"UserName": username, "Password": password},
            timeout=_TIMEOUT,
        ) as resp:
            if resp.status in (400, 401, 403, USER_NOT_VERIFIED):
                raise EobAuthError(f"login rejected ({resp.status})")
            if resp.status != 200:
                raise EobApiError(f"login failed ({resp.status})")
            data = _lower(await resp.json(content_type=None))
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise EobApiError(str(err)) from err
    try:
        return int(data["id"]), str(data["authtoken"])
    except (KeyError, TypeError, ValueError) as err:
        raise EobApiError("unexpected login response") from err


async def async_get_devices(
    session: aiohttp.ClientSession, user_id: int, token: str
) -> list[EobDevice]:
    """Return the account's thermostats that this integration supports."""
    try:
        async with session.get(
            f"{BASE_URL}/api/UsersDevices/{user_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=_TIMEOUT,
        ) as resp:
            if resp.status in (401, 403):
                raise EobAuthError(f"device list rejected ({resp.status})")
            if resp.status != 200:
                raise EobApiError(f"device list failed ({resp.status})")
            items = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise EobApiError(str(err)) from err
    devices: list[EobDevice] = []
    try:
        for raw in items:
            item = _lower(raw)
            device_type = int(item["devicetype"])
            if not is_supported_type(device_type) or not item.get("mqttpass"):
                continue
            devices.append(
                EobDevice(
                    unique_id=int(item["uniqueidentifier"]),
                    device_type=device_type,
                    name=str(item.get("name") or f"PT-WIFI {item['uniqueidentifier']}"),
                    mqtt_password=str(item["mqttpass"]),
                    firmware=item.get("firmwareversionstringfromdevice"),
                )
            )
    except (KeyError, TypeError, ValueError) as err:
        raise EobApiError("unexpected device list response") from err
    return devices
