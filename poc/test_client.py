"""Standalone test of custom_components/adam_audio (no Home Assistant needed).

python test_client.py <host> [<host> ...]
Prints device info, then wakes/sleeps each speaker and checks notifications arrive.
"""
import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components"))

from adam_audio.aseries import ASeriesSpeaker  # noqa: E402


async def exercise(host):
    info = await ASeriesSpeaker.probe(host)
    print(f"{host}: {info}")
    spk = ASeriesSpeaker(host)
    events = []
    spk.add_listener(lambda: events.append((spk.available, spk.asleep)))
    await spk.start()
    print(f"{host}: connected, asleep={spk.asleep}")
    await asyncio.sleep(5)  # keepalive must hold the session
    print(f"{host}: still available after 5s: {spk.available}")
    await spk.stop()
    print(f"{host}: listener events: {events}")


async def main():
    await asyncio.gather(*(exercise(h) for h in sys.argv[1:]))


logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(name)s %(message)s")
asyncio.run(main())
