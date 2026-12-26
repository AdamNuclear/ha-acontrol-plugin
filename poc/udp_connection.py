"""OCP.1 over UDP transport for aes70py.

aes70py only ships TCP and WebSocket transports. ADAM Audio A-Series speakers
only advertise ``_oca._udp`` (port 49494), so this adds a minimal UDP
connection: one OCP.1 message per datagram, a KeepAlive handshake on connect,
and retransmission of commands that get no response.
"""
from __future__ import annotations

import asyncio
import socket
import threading
import time

from aes70.controller.client_connection import ClientConnection
from aes70.ocp1.keepalive import KeepAlive

# Keep datagrams below a typical Ethernet MTU.
UDP_BATCH_SIZE = 1350


class UDPConnection(ClientConnection):
    is_reliable = False  # tells the base class to tolerate stray/duplicate PDUs

    def __init__(self, sock: socket.socket, options: dict):
        options = {**options, "batch": UDP_BATCH_SIZE}
        super().__init__(options)
        self.sock = sock
        self.retry_interval = options.get("retry_interval", 0.5)
        self.max_retries = options.get("max_retries", 6)
        self._stop = threading.Event()
        sock.settimeout(0.25)
        self._rx = threading.Thread(target=self._recv_loop, daemon=True)
        self._rx.start()
        self._retx = threading.Thread(target=self._retransmit_loop, daemon=True)
        self._retx.start()

    def _recv_loop(self):
        while not self._stop.is_set():
            try:
                data = self.sock.recv(65536)
            except TimeoutError:
                self._check_keepalive()
                continue
            except OSError as err:
                if not self._stop.is_set():
                    self.error(err)
                return
            if data:
                # Datagrams are self-contained; drop any partial leftovers.
                self.inbuf = None
                self.inpos = 0
                self.read(data)

    def _retransmit_loop(self):
        while not self._stop.wait(self.retry_interval / 2):
            pending = self._pending_commands
            if not pending:
                continue
            now = self._now()
            for handle, cmd in list(pending.items()):
                if now - cmd.last_sent < self.retry_interval:
                    continue
                if cmd.retries >= self.max_retries:
                    pending.pop(handle, None)
                    cmd.reject(TimeoutError(f"no response to command {handle}"))
                    continue
                cmd.retries += 1
                cmd.last_sent = now
                try:
                    self.send(cmd.command)
                    self.flush()
                except Exception as err:  # connection closed meanwhile
                    cmd.reject(err)

    def write(self, buf):
        self.sock.send(buf)
        super().write(buf)

    def cleanup(self):
        self._stop.set()
        super().cleanup()
        try:
            self.sock.close()
        except OSError:
            pass

    def _now(self):
        return time.monotonic()


async def connect(host: str, port: int = 49494, timeout: float = 6.0, keepalive: float = 5, **options) -> UDPConnection:
    """Open a UDP OCP.1 connection and wait for the device to answer a KeepAlive."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.connect((host, port))
    conn = UDPConnection(sock, options)

    loop = asyncio.get_running_loop()
    got_reply = asyncio.Event()
    orig_incoming = conn.incoming

    def incoming(pdus):
        if any(isinstance(p, KeepAlive) for p in pdus):
            loop.call_soon_threadsafe(got_reply.set)
        orig_incoming(pdus)

    conn.incoming = incoming

    deadline = loop.time() + timeout
    while not got_reply.is_set():
        conn.set_keepalive_interval(keepalive)
        conn.flush()
        try:
            await asyncio.wait_for(got_reply.wait(), 0.5)
        except TimeoutError:
            if loop.time() > deadline:
                conn.close()
                raise TimeoutError(f"{host}:{port} did not answer KeepAlive")
    conn.incoming = orig_incoming
    return conn
