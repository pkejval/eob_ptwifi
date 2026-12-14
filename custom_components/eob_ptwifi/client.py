"""MQTT connection to the Elektrobock cloud broker for one thermostat."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import ssl
import uuid
from collections.abc import Callable

import paho.mqtt.client as mqtt

from homeassistant.core import HomeAssistant

from .api import EobAuthError, EobDevice
from .protocol import (
    BROKER_HOST,
    BROKER_PORT,
    MessageKey,
    build_frame,
    mqtt_login,
    parse_frame,
    publish_topic,
    subscribe_topic,
)

_LOGGER = logging.getLogger(__name__)

CONNECT_TIMEOUT = 15
REQUEST_TIMEOUT = 10


class EobPinError(Exception):
    """The broker presented a certificate other than the pinned one."""


def _unverified_context() -> ssl.SSLContext:
    """TLS context without CA/hostname checks; trust is established by pinning.

    The vendor app disables certificate validation as well, so the broker
    certificate cannot be validated against the system CA store.
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def async_fetch_fingerprint() -> str:
    """Return the SHA-256 fingerprint of the broker certificate (for pinning)."""
    _reader, writer = await asyncio.wait_for(
        asyncio.open_connection(
            BROKER_HOST, BROKER_PORT, ssl=_unverified_context()
        ),
        CONNECT_TIMEOUT,
    )
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    finally:
        writer.close()
    return hashlib.sha256(der).hexdigest()


class EobConnection:
    """One authenticated MQTT session; request/response plus pushed frames."""

    def __init__(
        self,
        hass: HomeAssistant,
        device: EobDevice,
        fingerprint: str,
        on_push: Callable[[MessageKey, bytes], None],
    ) -> None:
        self._loop = hass.loop
        self._hass = hass
        self._device = device
        self._fingerprint = fingerprint
        self._on_push = on_push
        self._lock = asyncio.Lock()
        self._waiter: tuple[MessageKey, asyncio.Future[bytes]] | None = None
        self._connect_future: asyncio.Future[None] | None = None
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"ha-{uuid.uuid4().hex[:12]}",
        )
        self._client.username_pw_set(
            mqtt_login(device.unique_id), device.mqtt_password
        )
        self._client.tls_set_context(_unverified_context())
        self._client.reconnect_delay_set(1, 60)
        self._client.on_connect = self._thread_on_connect
        self._client.on_message = self._thread_on_message

    # -- paho thread callbacks -------------------------------------------------

    def _thread_on_connect(self, client, _userdata, _flags, reason_code, _props):
        error: Exception | None = None
        if reason_code.is_failure:
            if reason_code.value in (134, 135):  # bad credentials / not authorized
                error = EobAuthError(str(reason_code))
            else:
                error = ConnectionError(str(reason_code))
        else:
            der = client.socket().getpeercert(binary_form=True)
            if hashlib.sha256(der).hexdigest() != self._fingerprint:
                error = EobPinError("broker certificate changed")
                client.disconnect()
            else:
                client.subscribe(subscribe_topic(self._device.unique_id))
        self._loop.call_soon_threadsafe(self._resolve_connect, error)

    def _thread_on_message(self, _client, _userdata, msg):
        self._loop.call_soon_threadsafe(self._on_raw, bytes(msg.payload))

    # -- event loop side -------------------------------------------------------

    def _resolve_connect(self, error: Exception | None) -> None:
        fut = self._connect_future
        if fut is None or fut.done():
            return
        if error is None:
            fut.set_result(None)
        else:
            fut.set_exception(error)

    def _on_raw(self, raw: bytes) -> None:
        parsed = parse_frame(raw, self._device.device_type)
        if parsed is None:
            _LOGGER.debug("Ignoring malformed frame: %s", raw)
            return
        key, payload = parsed
        if self._waiter and self._waiter[0] == key and not self._waiter[1].done():
            self._waiter[1].set_result(payload)
        else:
            self._on_push(key, payload)

    async def async_connect(self) -> None:
        """Connect and subscribe; raises EobAuthError, EobPinError or ConnectionError."""
        self._connect_future = self._loop.create_future()
        self._client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=60)
        self._client.loop_start()
        try:
            await asyncio.wait_for(self._connect_future, CONNECT_TIMEOUT)
        except (EobAuthError, EobPinError):
            await self.async_disconnect()
            raise
        except (TimeoutError, ConnectionError) as err:
            await self.async_disconnect()
            raise ConnectionError(str(err) or "timeout") from err

    async def async_disconnect(self) -> None:
        """Stop the MQTT network thread."""
        self._client.disconnect()
        await self._hass.async_add_executor_job(self._client.loop_stop)

    async def async_send(self, key: MessageKey, payload: bytes = b"") -> None:
        """Publish a message without waiting for an answer."""
        info = self._client.publish(
            publish_topic(self._device.unique_id),
            build_frame(key, payload, self._device.device_type),
        )
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(mqtt.error_string(info.rc))

    async def async_request(self, key: MessageKey, payload: bytes = b"") -> bytes:
        """Publish a message and wait for the answer carrying the same type bytes."""
        async with self._lock:
            fut: asyncio.Future[bytes] = self._loop.create_future()
            self._waiter = (key, fut)
            try:
                await self.async_send(key, payload)
                return await asyncio.wait_for(fut, REQUEST_TIMEOUT)
            finally:
                self._waiter = None
