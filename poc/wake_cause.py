"""Find out what wakes the speaker. Announces each phase with macOS `say`; watch the LED."""
import asyncio
import subprocess
import sys

from aes70.controller.control_classes.ocaswitch import OcaSwitch
from aes70.controller.remote_device import RemoteDevice

from udp_connection import connect

SLEEP_ONO = 50528364


def say(msg):
    print(msg, flush=True)
    subprocess.run(["say", msg])


async def main(host):
    say("one. sending sleep, then closing the connection")
    conn = await connect(host)
    await OcaSwitch(SLEEP_ONO, RemoteDevice(conn)).SetPosition(1)
    conn.close()
    await asyncio.sleep(15)

    say("two. opening new connection, keepalive only")
    conn = await connect(host)
    await asyncio.sleep(12)

    say("three. reading sleep state")
    pos = (await OcaSwitch(SLEEP_ONO, RemoteDevice(conn)).GetPosition()).item(0)
    print("position:", pos)
    await asyncio.sleep(12)

    say("four. sending wake")
    await OcaSwitch(SLEEP_ONO, RemoteDevice(conn)).SetPosition(0)
    conn.close()
    say("done")


asyncio.run(main(sys.argv[1]))
