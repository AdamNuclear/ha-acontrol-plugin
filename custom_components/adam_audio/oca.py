"""Minimal asyncio AES70 / OCP.1 client over UDP.

Implements only what the ADAM Audio A-Series speakers need: KeepAlive,
commands with responses (retransmitted, since UDP is unreliable), and
PropertyChanged notifications. No Home Assistant imports, so it can be
tested standalone.

Wire format (AES70-3, all big-endian):
  message  = 0x3B | version u16 (=1) | size u32 (excl. sync byte) | type u8 | count u16 | PDUs
  command  = size u32 | handle u32 | target ONo u32 | method level u16 | method index u16 | nparams u8 | params
  response = size u32 | handle u32 | status u8 | nparams u8 | params
  notif.   = size u32 | target u32 | method u16 u16 | nparams u8 | context blob | event (ONo u32, u16, u16) | data
  keepalive = seconds u16 | or milliseconds u32
"""
from __future__ import annotations

import asyncio
import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 49494

SYNC = 0x3B
PROTOCOL_VERSION = 1
HEADER_SIZE = 10  # including the sync byte

TYPE_COMMAND = 0
TYPE_COMMAND_RRQ = 1
TYPE_NOTIFICATION = 2
TYPE_RESPONSE = 3
TYPE_KEEPALIVE = 4

# Well-known object numbers (AES70-2 OcaManagerDefaultObjectNumbers).
ONO_DEVICE_MANAGER = 1
ONO_SUBSCRIPTION_MANAGER = 4

# Controller-side method the device addresses notifications to. Arbitrary but
# must be non-zero; this is what other AES70 controllers use.
SUBSCRIBER_ONO = 1055

STATUS_NAMES = {
    1: "ProtocolVersionError", 2: "DeviceError", 3: "Locked", 4: "BadFormat",
    5: "BadONo", 6: "ParameterError", 7: "ParameterOutOfRange", 8: "NotImplemented",
    9: "InvalidRequest", 10: "ProcessingFailed", 11: "BadMethod", 12: "PartiallySucceeded",
    13: "Timeout", 14: "BufferOverflow", 15: "PermissionDenied",
}


class OcaError(Exception):
    """Base error."""


class OcaTimeout(OcaError):
    """The device did not answer."""


class OcaStatusError(OcaError):
    """The device answered with a non-OK status."""

    def __init__(self, status: int, ono: int, method: tuple[int, int]) -> None:
        self.status = status
        super().__init__(
            f"{STATUS_NAMES.get(status, status)} from ONo {ono} method {method[0]}.{method[1]}"
        )


# --- primitive codecs -------------------------------------------------------

def enc_u16(v: int) -> bytes:
    return struct.pack("!H", v)


def enc_string(s: str) -> bytes:
    return struct.pack("!H", len(s)) + s.encode("utf-8")


def enc_blob(b: bytes = b"") -> bytes:
    return struct.pack("!H", len(b)) + b


class Reader:
    """Sequential decoder over a bytes buffer."""

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def u8(self) -> int:
        v = self.data[self.pos]
        self.pos += 1
        return v

    def u16(self) -> int:
        (v,) = struct.unpack_from("!H", self.data, self.pos)
        self.pos += 2
        return v

    def i8(self) -> int:
        (v,) = struct.unpack_from("!b", self.data, self.pos)
        self.pos += 1
        return v

    def i16(self) -> int:
        (v,) = struct.unpack_from("!h", self.data, self.pos)
        self.pos += 2
        return v

    def u32(self) -> int:
        (v,) = struct.unpack_from("!I", self.data, self.pos)
        self.pos += 4
        return v

    def f32(self) -> float:
        (v,) = struct.unpack_from("!f", self.data, self.pos)
        self.pos += 4
        return v

    def blob(self) -> bytes:
        n = self.u16()
        v = self.data[self.pos:self.pos + n]
        self.pos += n
        return v

    def string(self) -> str:
        """OcaString: u16 count of code points, then UTF-8 bytes."""
        n = self.u16()
        start = self.pos
        for _ in range(n):
            b = self.data[self.pos]
            self.pos += 1 if b < 0x80 else 2 if b < 0xE0 else 3 if b < 0xF0 else 4
        return self.data[start:self.pos].decode("utf-8")


# --- messages ---------------------------------------------------------------

def encode_message(msg_type: int, pdus: list[bytes]) -> bytes:
    body = b"".join(pdus)
    size = HEADER_SIZE - 1 + len(body)
    return struct.pack("!BHIBH", SYNC, PROTOCOL_VERSION, size, msg_type, len(pdus)) + body


def encode_command(handle: int, ono: int, level: int, index: int, params: list[bytes]) -> bytes:
    p = b"".join(params)
    size = 4 + 4 + 4 + 2 + 2 + 1 + len(p)
    return struct.pack("!IIIHHB", size, handle, ono, level, index, len(params)) + p


def encode_keepalive(seconds: int) -> bytes:
    return encode_message(TYPE_KEEPALIVE, [enc_u16(seconds)])


@dataclass
class Notification:
    emitter: int
    event_level: int
    event_index: int
    data: bytes


@dataclass
class _Pending:
    future: asyncio.Future
    datagram: bytes
    ono: int
    method: tuple[int, int]


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, client: OcaClient) -> None:
        self.client = client

    def datagram_received(self, data: bytes, addr) -> None:
        self.client._datagram_received(data)

    def error_received(self, exc: Exception) -> None:
        _LOGGER.debug("UDP error from %s: %s", self.client.host, exc)

    def connection_lost(self, exc: Exception | None) -> None:
        self.client._transport_lost()


class OcaClient:
    """One OCP.1/UDP session with one device.

    The device considers the session alive while it receives KeepAlives; we
    send one every second with a 3 s timeout (same as ADAM's own app) and treat
    the device as gone when nothing arrives for `dead_after` seconds.
    """

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        *,
        keepalive: int = 3,
        dead_after: float = 10.0,
        retry_interval: float = 0.6,
        retries: int = 4,
    ) -> None:
        self.host = host
        self.port = port
        self.keepalive = keepalive
        self.dead_after = dead_after
        self.retry_interval = retry_interval
        self.retries = retries
        self._transport: asyncio.DatagramTransport | None = None
        self._pending: dict[int, _Pending] = {}
        self._next_handle = 1
        self._last_rx = 0.0
        self._tasks: list[asyncio.Task] = []
        self._notification_cb: Callable[[Notification], None] | None = None
        self._disconnect_cb: Callable[[], None] | None = None
        self._got_keepalive: asyncio.Event | None = None
        self._closed = False

    @property
    def connected(self) -> bool:
        return self._transport is not None and not self._closed

    def on_notification(self, cb: Callable[[Notification], None]) -> None:
        self._notification_cb = cb

    def on_disconnect(self, cb: Callable[[], None]) -> None:
        self._disconnect_cb = cb

    async def connect(self, timeout: float = 5.0) -> None:
        """Open the socket and wait for the device to answer our KeepAlive."""
        loop = asyncio.get_running_loop()
        self._closed = False
        self._got_keepalive = asyncio.Event()
        self._transport, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(self), remote_addr=(self.host, self.port)
        )
        try:
            async with asyncio.timeout(timeout):
                while not self._got_keepalive.is_set():
                    self._send(encode_keepalive(self.keepalive))
                    try:
                        async with asyncio.timeout(0.5):
                            await self._got_keepalive.wait()
                    except TimeoutError:
                        pass
        except TimeoutError:
            self._close_transport()
            raise OcaTimeout(f"{self.host}:{self.port} did not answer KeepAlive") from None
        self._tasks = [
            loop.create_task(self._keepalive_loop(), name=f"oca-keepalive-{self.host}"),
            loop.create_task(self._retransmit_loop(), name=f"oca-retx-{self.host}"),
        ]

    async def close(self) -> None:
        # UDP has no "goodbye": the device keeps the session (and A-Series speakers
        # only allow two) until three keepalive periods pass. Announcing a 1 s
        # keepalive right before going quiet makes it drop the session at once.
        if self._transport is not None and not self._closed:
            self._send(encode_keepalive(1))
        self._closed = True
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._tasks = []
        self._close_transport()

    async def call(self, ono: int, level: int, index: int, *params: bytes) -> Reader:
        """Invoke a method and return a Reader positioned at its return values."""
        if not self.connected:
            raise OcaError("not connected")
        handle = self._next_handle
        self._next_handle = (self._next_handle + 1) & 0xFFFFFFFF or 1
        datagram = encode_message(
            TYPE_COMMAND_RRQ, [encode_command(handle, ono, level, index, list(params))]
        )
        fut = asyncio.get_running_loop().create_future()
        self._pending[handle] = _Pending(fut, datagram, ono, (level, index))
        self._send(datagram)
        try:
            async with asyncio.timeout(self.retry_interval * (self.retries + 1) + 0.5):
                return await fut
        except TimeoutError:
            raise OcaTimeout(f"{self.host}: no response from ONo {ono} {level}.{index}") from None
        finally:
            self._pending.pop(handle, None)

    async def subscribe_property_changes(self, ono: int) -> None:
        """AddSubscription for OcaRoot PropertyChanged (event 1.1) on `ono`."""
        event = struct.pack("!IHH", ono, 1, 1)
        subscriber = struct.pack("!IHH", SUBSCRIBER_ONO, 1, 1)
        delivery_reliable = bytes([1])
        await self.call(
            ONO_SUBSCRIPTION_MANAGER, 3, 1, event, subscriber, enc_blob(), delivery_reliable, enc_blob()
        )

    # --- internals ----------------------------------------------------------

    def _send(self, data: bytes) -> None:
        if self._transport is not None:
            self._transport.sendto(data)

    def _close_transport(self) -> None:
        transport, self._transport = self._transport, None
        if transport is not None:
            transport.close()
        for p in self._pending.values():
            if not p.future.done():
                p.future.set_exception(OcaError("connection closed"))
        self._pending.clear()

    def _transport_lost(self) -> None:
        if not self._closed:
            self._lost()

    def _lost(self) -> None:
        if self._closed:
            return
        _LOGGER.debug("%s: connection lost", self.host)
        self._closed = True
        for t in self._tasks:
            t.cancel()
        self._close_transport()
        if self._disconnect_cb:
            self._disconnect_cb()

    async def _keepalive_loop(self) -> None:
        loop = asyncio.get_running_loop()
        ka = encode_keepalive(self.keepalive)
        while True:
            await asyncio.sleep(1)
            if loop.time() - self._last_rx > self.dead_after:
                _LOGGER.debug("%s: no traffic for %.0fs", self.host, self.dead_after)
                self._lost()
                return
            self._send(ka)

    async def _retransmit_loop(self) -> None:
        while True:
            await asyncio.sleep(self.retry_interval)
            for p in list(self._pending.values()):
                if not p.future.done():
                    self._send(p.datagram)

    def _datagram_received(self, data: bytes) -> None:
        self._last_rx = asyncio.get_running_loop().time()
        pos = 0
        while pos + HEADER_SIZE <= len(data):
            if data[pos] != SYNC:
                _LOGGER.debug("%s: bad sync byte, dropping datagram", self.host)
                return
            _, size, msg_type, count = struct.unpack_from("!HIBH", data, pos + 1)
            end = pos + 1 + size
            r = Reader(data[:end], pos + HEADER_SIZE)
            try:
                for _ in range(count):
                    self._handle_pdu(msg_type, r)
            except (struct.error, IndexError, UnicodeDecodeError) as err:
                _LOGGER.debug("%s: malformed message type %d: %s", self.host, msg_type, err)
            pos = end

    def _handle_pdu(self, msg_type: int, r: Reader) -> None:
        if msg_type == TYPE_KEEPALIVE:
            # Rest of the message is the timeout; nothing to do with it.
            r.pos = len(r.data)
            if self._got_keepalive is not None:
                self._got_keepalive.set()
        elif msg_type == TYPE_RESPONSE:
            start = r.pos
            size = r.u32()
            handle = r.u32()
            status = r.u8()
            r.u8()  # param count
            body = Reader(r.data[:start + size], r.pos)
            r.pos = start + size
            p = self._pending.get(handle)
            if p is None or p.future.done():
                return  # duplicate answer to a retransmitted command
            if status:
                p.future.set_exception(OcaStatusError(status, p.ono, p.method))
            else:
                p.future.set_result(body)
        elif msg_type == TYPE_NOTIFICATION:
            start = r.pos
            size = r.u32()
            r.u32()  # target (our subscriber ONo)
            r.u16(), r.u16()  # method
            r.u8()  # param count
            r.blob()  # context
            emitter, level, index = r.u32(), r.u16(), r.u16()
            data = r.data[r.pos:start + size]
            r.pos = start + size
            if self._notification_cb:
                try:
                    self._notification_cb(Notification(emitter, level, index, data))
                except Exception:  # noqa: BLE001 - never let a callback kill the receiver
                    _LOGGER.exception("%s: notification callback failed", self.host)
        else:
            # Commands from the device are not expected; skip this PDU.
            start = r.pos
            r.pos = start + r.u32()
