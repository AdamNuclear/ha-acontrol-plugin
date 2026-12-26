"""Check push updates and that connecting does not wake a sleeping speaker."""
import asyncio
import logging
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "custom_components"))

from adam_audio.aseries import ASeriesSpeaker  # noqa: E402

VENV_PY = str(HERE.parent / ".venv/bin/python")


def external(cmd, host):
    """Change state from a *different* controller (the aes70py PoC)."""
    subprocess.run([VENV_PY, "power.py", cmd, host], cwd=HERE, check=True)


async def main(host):
    spk = ASeriesSpeaker(host)
    seen = []
    spk.add_listener(lambda: seen.append(spk.asleep))
    await spk.start()
    print("start: asleep =", spk.asleep)

    await asyncio.to_thread(external, "off", host)
    await asyncio.sleep(2)
    print("after external sleep, integration sees asleep =", spk.asleep)
    await spk.stop()

    await asyncio.sleep(5)
    spk2 = ASeriesSpeaker(host)
    await spk2.start()
    print("fresh session while asleep: asleep =", spk2.asleep)
    await asyncio.sleep(5)
    await spk2.refresh()
    print("5s later: asleep =", spk2.asleep)
    await spk2.set_asleep(False)
    print("woke via integration: asleep =", spk2.asleep)
    await asyncio.sleep(2)
    await spk2.refresh()
    print("confirmed by device: asleep =", spk2.asleep)
    await spk2.stop()
    print("listener values in first session:", seen)


logging.basicConfig(level=logging.INFO)
asyncio.run(main(sys.argv[1]))
