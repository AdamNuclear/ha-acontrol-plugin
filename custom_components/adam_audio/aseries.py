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
# OcaSwitch "Globals Block/DSP Block/Voicing Select": 0 = Pure, 1 = UNR,
# 2 = Ext (Sonarworks SoundID profile stored on the speaker; "EXT" on the rear panel).
ONO_VOICING = 50397289
# OcaSwitch "Input Block/Input Select": 0 = RCA (unbalanced), 1 = XLR (balanced).
ONO_INPUT = 16842763
# OcaSwitch "Outputs Block/Output Mode": positions 1..5. A Control's mute sets 5 and
# unmute sets 1 (front LED flashes red while muted); 2..4 are not known.
ONO_OUTPUT_MODE = 33619989
OUTPUT_MODE_NORMAL = 1
OUTPUT_MODE_MUTED = 5
# OcaInt8Actuators "Globals Block/DSP Block/EQ ...": the room adaptation filters of
# A Control's basic adaptation, in steps (0 = flat). Ranges as reported by an A7V,
# with the gain per the A Series manual (4.1): bass -2..+1 (2 dB/step, -4..+2 dB),
# desk -2..0 (2 dB/step, -4..0 dB), presence -1..+1 (1 dB/step), treble -1..+1 (1.5 dB/step).
ONO_EQ_BASS = 50397285
ONO_EQ_DESK = 50397286
ONO_EQ_PRESENCE = 50397287
ONO_EQ_TREBLE = 50397288
# OcaUint8Actuator "Globals Block/DSP Block/Delay": 0..100 in 0.1 ms steps (0..10 ms).
ONO_DELAY = 50397283
# OcaInt8Actuator "Globals Block/Identify Block/Identify": a trigger. Setting 1 makes
# the front LED blink for a while; the setting reads back 0 right away.
ONO_IDENTIFY = 50593804
# OcaStringActuator "Globals Block/Identify Block/Device Name" (user-set name, e.g. "ASeries-left").
ONO_DEVICE_NAME = 50593843

# Method / property ids.
SWITCH_GET_POSITION = (4, 1)
SWITCH_SET_POSITION = (4, 2)
SWITCH_PROP_POSITION = (4, 1)
STRING_ACTUATOR_GET_SETTING = (5, 1)
# Basic actuators (OcaInt8Actuator, OcaUint8Actuator, ...) share these ids.
ACTUATOR_GET_SETTING = (5, 1)  # -> setting, min, max
ACTUATOR_SET_SETTING = (5, 2)
ACTUATOR_PROP_SETTING = (5, 1)
DM_GET_SERIAL = (3, 3)
DM_GET_DEVICE_NAME = (3, 4)  # network name, e.g. "ASeries-481382"
DM_GET_MODEL_DESCRIPTION = (3, 6)

EVENT_PROPERTY_CHANGED = (1, 1)

# Switches whose position is read on connect and followed through notifications.
TRACKED_SWITCHES = (ONO_SLEEP, ONO_VOICING, ONO_INPUT, ONO_OUTPUT_MODE)
# Basic actuators read (with their range) on connect and followed through
# notifications, with the struct format of their value: b = int8, B = uint8.
TRACKED_ACTUATORS = {
    ONO_EQ_BASS: "b",
    ONO_EQ_DESK: "b",
    ONO_EQ_PRESENCE: "b",
    ONO_EQ_TREBLE: "b",
    ONO_DELAY: "B",
}

VOICING_PURE = 0
VOICING_UNR = 1
VOICING_EXT = 2

INPUT_RCA = 0
INPUT_XLR = 1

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
    """Keeps one AES70 session to a speaker open and tracks its switches (sleep, voicing, input, mute) and
    actuator settings (room adaptation EQ, delay).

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
        # Last known position of each tracked switch, by ONo.
        self.positions: dict[int, int] = {}
        # Output mode to restore on unmute.
        self._unmuted_output_mode = OUTPUT_MODE_NORMAL
        # Last known raw setting and (min, max) range of each tracked actuator, by ONo.
        self.settings: dict[int, int] = {}
        self.ranges: dict[int, tuple[int, int]] = {}
        self._client: OcaClient | None = None
        self._listeners: list[Callable[[], None]] = []
        self._runner: asyncio.Task | None = None
        self._connected = asyncio.Event()
        self._lost = asyncio.Event()
        self._stopping = False

    @property
    def available(self) -> bool:
        return self._connected.is_set()

    @property
    def asleep(self) -> bool | None:
        pos = self.positions.get(ONO_SLEEP)
        return None if pos is None else pos == 1

    @property
    def muted(self) -> bool | None:
        pos = self.positions.get(ONO_OUTPUT_MODE)
        return None if pos is None else pos == OUTPUT_MODE_MUTED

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
        await self.set_switch(ONO_SLEEP, 1 if asleep else 0)

    async def set_muted(self, muted: bool) -> None:
        await self.set_switch(
            ONO_OUTPUT_MODE, OUTPUT_MODE_MUTED if muted else self._unmuted_output_mode
        )

    async def refresh(self) -> None:
        client = self._require_client()
        for ono in TRACKED_SWITCHES:
            r = await client.call(ono, *SWITCH_GET_POSITION)
            self._set_position(ono, r.u16())
        for ono, fmt in TRACKED_ACTUATORS.items():
            r = await client.call(ono, *ACTUATOR_GET_SETTING)
            value, lo, hi = struct.unpack_from("!" + fmt * 3, r.data, r.pos)
            self.ranges[ono] = (lo, hi)
            self._set_setting(ono, value)

    async def set_setting(self, ono: int, value: int) -> None:
        """Set one of TRACKED_ACTUATORS (raw value); the speaker refuses values outside its range."""
        client = self._require_client()
        await client.call(ono, *ACTUATOR_SET_SETTING, struct.pack("!" + TRACKED_ACTUATORS[ono], value))
        self._set_setting(ono, value)

    async def identify(self) -> None:
        """Blink the front LED."""
        client = self._require_client()
        await client.call(ONO_IDENTIFY, *ACTUATOR_SET_SETTING, struct.pack("!b", 1))

    # --- internals ------------------------------------------------------------

    def _require_client(self) -> OcaClient:
        if not self._client or not self._client.connected:
            raise OcaError(f"{self.host} is not connected")
        return self._client

    def _notify(self) -> None:
        for cb in list(self._listeners):
            cb()

    async def set_switch(self, ono: int, position: int) -> None:
        """Set the position of one of TRACKED_SWITCHES."""
        client = self._require_client()
        await client.call(ono, *SWITCH_SET_POSITION, enc_u16(position))
        # The notification will confirm; set optimistically so the UI is snappy.
        self._set_position(ono, position)

    def _set_position(self, ono: int, position: int) -> None:
        if ono == ONO_OUTPUT_MODE and position != OUTPUT_MODE_MUTED:
            self._unmuted_output_mode = position
        if self.positions.get(ono) != position:
            self.positions[ono] = position
            self._notify()

    def _set_setting(self, ono: int, value: int) -> None:
        if self.settings.get(ono) != value:
            self.settings[ono] = value
            self._notify()

    def _on_notification(self, n: Notification) -> None:
        if (n.event_level, n.event_index) != EVENT_PROPERTY_CHANGED:
            return
        # PropertyChanged data: property id (u16, u16), new value, change type (u8).
        prop = struct.unpack_from("!HH", n.data, 0)
        if n.emitter in TRACKED_SWITCHES and prop == SWITCH_PROP_POSITION:
            (pos,) = struct.unpack_from("!H", n.data, 4)
            self._set_position(n.emitter, pos)
        elif n.emitter in TRACKED_ACTUATORS and prop == ACTUATOR_PROP_SETTING:
            (value,) = struct.unpack_from("!" + TRACKED_ACTUATORS[n.emitter], n.data, 4)
            self._set_setting(n.emitter, value)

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
                for ono in (*TRACKED_SWITCHES, *TRACKED_ACTUATORS):
                    await client.subscribe_property_changes(ono)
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
