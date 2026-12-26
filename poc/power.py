"""Switch ADAM Audio A-Series speakers on (awake) / off (sleep) over AES70.

Usage:
  python power.py status <host> [<host> ...]
  python power.py on     <host> [<host> ...]
  python power.py off    <host> [<host> ...]

The "Sleep" control is an OcaSwitch at role path
"Globals Block/Config Block/Sleep" (ONo 0x03030C6C): position 0 = awake, 1 = sleep.
"""
import asyncio
import sys

from aes70.controller.control_classes.ocaswitch import OcaSwitch
from aes70.controller.remote_device import RemoteDevice

from udp_connection import connect

SLEEP_ONO = 50528364  # Globals Block/Config Block/Sleep


async def run(cmd: str, host: str):
    conn = await connect(host)
    try:
        dev = RemoteDevice(conn)
        sleep = OcaSwitch(SLEEP_ONO, dev)
        if cmd in ("on", "off"):
            await sleep.SetPosition(1 if cmd == "off" else 0)
        pos = (await sleep.GetPosition()).item(0)
        name = await dev.DeviceManager.GetDeviceName()
        print(f"{host} ({name}): {'SLEEP (off)' if pos else 'AWAKE (on)'}")
    finally:
        conn.close()


async def main():
    cmd, hosts = sys.argv[1], sys.argv[2:]
    assert cmd in ("status", "on", "off") and hosts, __doc__
    await asyncio.gather(*(run(cmd, h) for h in hosts))


if __name__ == "__main__":
    asyncio.run(main())
