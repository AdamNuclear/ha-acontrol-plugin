"""ADAM Audio A-Series speaker (A4V, A7V, A8H, A44H, A77H) over AES70.

Object numbers were found by walking the device tree of an A7V
(firmware as of 2026-12); role paths are given for reference.
"""
from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from .oca import (
    DEFAULT_PORT,
    ONO_DEVICE_MANAGER,
    Notification,
    OcaClient,
    OcaError,
    enc_u16,
)

_LOGGER = logging.getLogger(__name__)

# OcaSwitch "Globals Block/Config Block/Sleep": position 0 = awake, 1 = sleep.
ONO_SLEEP = 50528364
# OcaStringActuator "Globals Block/Identify Block/Device Name" (user-set name, e.g. "ASeries-left").
ONO_DEVICE_NAME = 50593843

# Method / property ids.
SWITCH_GET_POSITION = (4, 1)
SWITCH_SET_POSITION = (4, 2)
SWITCH_PROP_POSITION = (4, 1)
STRING_ACTUATOR_GET_SETTING = (5, 1)
DM_GET_SERIAL = (3, 3)
DM_GET_DEVICE_NAME = (3, 4)  # network name, e.g. "ASeries-481382"
DM_GET_MODEL_DESCRIPTION = (3, 6)

EVENT_PROPERTY_CHANGED = (1, 1)

# Async callable turning a configured host (IP or mDNS name) into an IP address;
# raises OSError/LookupError when it cannot.
Resolver = Callable[[str], Awaitable[str]]

RECONNECT_MIN = 2.0
RECONNECT_MAX = 60.0


@dataclass
class DeviceInfo:
    serial: str
    network_name: str
    name: str
    manufacturer: str
    model: str
    hw_version: str


class ASeriesSpeaker:
    """Keeps one AES70 session to a speaker open and tracks its sleep state.

    Call `start()` once; the session then reconnects by itself. Listeners
    registered with `add_listener` are called on every state or
    availability change.
    """

    def __init__(
        self, host: str, port: int = DEFAULT_PORT, resolver: Resolver | None = None
    ) -> None:
        # `host` is what was configured (mDNS name such as "ASeries-481382.local",
        # or an IP); `address` is the IP it last resolved to.
        self.host = host
        self.port = port
        self.address: str | None = None
        self._resolver = resolver
        self.info: DeviceInfo | None = None
        self.asleep: bool | None = None
        self._client: OcaClient | None = None
        self._listeners: list[Callable[[], None]] = []
        self._runner: asyncio.Task | None = None
        self._connected = asyncio.Event()
        self._lost = asyncio.Event()
        self._stopping = False

    @property
    def available(self) -> bool:
        return self._connected.is_set()

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(cb)
        return lambda: self._listeners.remove(cb)

    # --- one-shot helpers (config flow) -------------------------------------

    @classmethod
    async def probe(
        cls, host: str, port: int = DEFAULT_PORT, resolver: Resolver | None = None
    ) -> DeviceInfo:
        """Connect, read the device identity, disconnect."""
        address = await resolver(host) if resolver else host
        client = OcaClient(address, port)
        await client.connect()
        try:
            return await cls._read_info(client)
        finally:
            await client.close()

    # --- lifecycle -----------------------------------------------------------

    async def start(self, first_connect_timeout: float = 10.0) -> None:
        """Start the session loop; raise if the first connect does not succeed in time."""
        self._stopping = False
        self._runner = asyncio.get_running_loop().create_task(
            self._run(), name=f"adam-audio-{self.host}"
        )
        try:
            async with asyncio.timeout(first_connect_timeout):
                await self._connected.wait()
        except TimeoutError:
            await self.stop()
            raise OcaError(f"could not connect to {self.host}") from None

    async def stop(self) -> None:
        self._stopping = True
        if self._runner:
            self._runner.cancel()
            try:
                await self._runner
            except asyncio.CancelledError:
                pass
            self._runner = None
        if self._client:
            await self._client.close()
            self._client = None
        self._connected.clear()

    # --- control ---------------------------------------------------------------

    async def set_asleep(self, asleep: bool) -> None:
        client = self._require_client()
        await client.call(ONO_SLEEP, *SWITCH_SET_POSITION, enc_u16(1 if asleep else 0))
        # The notification will confirm; set optimistically so the UI is snappy.
        self._set_state(asleep)

    async def refresh(self) -> None:
        client = self._require_client()
        r = await client.call(ONO_SLEEP, *SWITCH_GET_POSITION)
        self._set_state(r.u16() == 1)

    # --- internals ------------------------------------------------------------

    def _require_client(self) -> OcaClient:
        if not self._client or not self._client.connected:
            raise OcaError(f"{self.host} is not connected")
        return self._client

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    def _set_state(self, asleep: bool) -> None:
        if asleep != self.asleep:
            self.asleep = asleep
            self._notify()

    def _on_notification(self, n: Notification) -> None:
        if n.emitter != ONO_SLEEP or (n.event_level, n.event_index) != EVENT_PROPERTY_CHANGED:
            return
        # PropertyChanged data: property id (u16, u16), new value, change type (u8).
        level, index = struct.unpack_from("!HH", n.data, 0)
        if (level, index) == SWITCH_PROP_POSITION:
            (pos,) = struct.unpack_from("!H", n.data, 4)
            self._set_state(pos == 1)

    async def _run(self) -> None:
        delay = RECONNECT_MIN
        while not self._stopping:
            address = await self._resolve()
            if address is None:
                _LOGGER.debug("%s: cannot resolve (retry in %.0fs)", self.host, delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX)
                continue
            client = OcaClient(address, self.port)
            self._lost.clear()
            client.on_disconnect(self._lost.set)
            client.on_notification(self._on_notification)
            try:
                await client.connect()
                if self.info is None:
                    self.info = await self._read_info(client)
                await client.subscribe_property_changes(ONO_SLEEP)
                self._client = client
                await self.refresh()
            except (OcaError, OSError) as err:
                _LOGGER.debug("%s: connect failed: %s (retry in %.0fs)", self.host, err, delay)
                await client.close()
                self._client = None
                await asyncio.sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX)
                continue

            delay = RECONNECT_MIN
            self.address = address
            _LOGGER.info("Connected to ADAM Audio speaker %s (%s)", self.host, address)
            self._connected.set()
            self._notify()

            await self._lost.wait()

            _LOGGER.info("Lost connection to ADAM Audio speaker at %s", self.host)
            self._connected.clear()
            self._client = None
            await client.close()
            self._notify()

    async def _resolve(self) -> str | None:
        """Resolve the configured host on every (re)connect, so DHCP changes are followed.

        Falls back to the last address that worked if resolution fails.
        """
        if self._resolver is None:
            return self.host
        try:
            return await self._resolver(self.host)
        except (OSError, LookupError) as err:
            if self.address:
                _LOGGER.debug("%s: resolve failed (%s), using last address %s", self.host, err, self.address)
            return self.address

    @staticmethod
    async def _read_info(client: OcaClient) -> DeviceInfo:
        serial = (await client.call(ONO_DEVICE_MANAGER, *DM_GET_SERIAL)).string()
        network_name = (await client.call(ONO_DEVICE_MANAGER, *DM_GET_DEVICE_NAME)).string()
        r = await client.call(ONO_DEVICE_MANAGER, *DM_GET_MODEL_DESCRIPTION)
        manufacturer, model, hw_version = r.string(), r.string(), r.string()
        try:
            name = (await client.call(ONO_DEVICE_NAME, *STRING_ACTUATOR_GET_SETTING)).string()
        except OcaError:
            name = network_name
        return DeviceInfo(serial, network_name, name or network_name, manufacturer, model, hw_version)
