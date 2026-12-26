"""Dump the AES70 object tree of a speaker: role path, class, ONo and readable properties.

Usage: python discover.py <host> [port]
"""
import asyncio
import sys

from aes70.controller.remote_device import RemoteDevice

from udp_connection import connect


async def main(host: str, port: int):
    conn = await connect(host, port)
    dev = RemoteDevice(conn)
    dm = dev.DeviceManager
    for name in ("GetModelGUID", "GetModelDescription", "GetDeviceName", "GetDeviceRole",
                 "GetSerialNumber", "GetState", "GetOperationalState"):
        try:
            print(f"DeviceManager.{name}: {await getattr(dm, name)()}")
        except Exception as e:
            print(f"DeviceManager.{name}: <{e!r}>")

    rolemap = await dev.get_role_map()
    for path, obj in sorted(rolemap.items()):
        line = f"{path:50s} {type(obj).__name__:28s} ONo={obj.ObjectNumber}"
        for getter in ("GetPosition", "GetSetting", "GetState", "GetGain", "GetReading", "GetPositionNames"):
            if hasattr(obj, getter):
                try:
                    line += f" {getter[3:]}={await getattr(obj, getter)()}"
                except Exception as e:
                    line += f" {getter[3:]}=<{type(e).__name__}>"
        print(line)
    conn.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 49494))
