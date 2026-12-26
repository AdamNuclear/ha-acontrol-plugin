"""Probe how the Sleep switch behaves over time within one session, and across reconnects."""
import asyncio
import sys
import time

from aes70.controller.control_classes.ocaswitch import OcaSwitch
from aes70.controller.remote_device import RemoteDevice

from udp_connection import connect

SLEEP_ONO = 50528364


async def pos(sw):
    return (await sw.GetPosition()).item(0)


async def main(host, hold):
    conn = await connect(host, timeout=6)
    sw = OcaSwitch(SLEEP_ONO, RemoteDevice(conn))
    await sw.SetPosition(1)
    t0 = time.monotonic()
    while time.monotonic() - t0 < hold:
        print(f"[same session] t={time.monotonic()-t0:4.1f}s sleep={await pos(sw)}", flush=True)
        await asyncio.sleep(2)
    conn.close()
    print("closed session")
    await asyncio.sleep(3)
    conn = await connect(host, timeout=6)
    sw = OcaSwitch(SLEEP_ONO, RemoteDevice(conn))
    print(f"[new session] sleep={await pos(sw)}")
    await sw.SetPosition(0)
    print(f"[new session] restored, sleep={await pos(sw)}")
    conn.close()


asyncio.run(main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 16))
