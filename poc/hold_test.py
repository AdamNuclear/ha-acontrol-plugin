"""Sleep the speaker(s) and keep the connection open (keepalive only) for N seconds, then close."""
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


async def main(hold, hosts):
    conns = [await connect(h) for h in hosts]
    say("sleep now, holding connection")
    await asyncio.gather(*(OcaSwitch(SLEEP_ONO, RemoteDevice(c)).SetPosition(1) for c in conns))
    for t in range(0, int(hold), 10):
        await asyncio.sleep(10)
        say(f"{t + 10} seconds")
    say("closing connection, no wake sent")
    for c in conns:
        c.close()


asyncio.run(main(float(sys.argv[1]), sys.argv[2:]))
