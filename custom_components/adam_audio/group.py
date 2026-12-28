"""A speaker group: one virtual device that controls two or more configured speakers together.

Useful for a stereo pair as well as surround (e.g. Dolby Atmos) setups.
`SpeakerGroup` offers the same interface the entities use on `ASeriesSpeaker`
(`available`, `positions`, `settings`, `ranges`, setters, `add_listener`), so
every entity class works for a group unchanged:

- a value is shown only when all speakers agree; otherwise it is unknown;
- a change is sent to all speakers at once.

It holds no sessions of its own: it looks the member speaker config entries up on
every use, so the speakers can load, reload or go offline in any order.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .aseries import ONO_OUTPUT_MODE, ONO_SLEEP, OUTPUT_MODE_MUTED, ASeriesSpeaker, DeviceInfo
from .const import DOMAIN, SIGNAL_SPEAKER_UPDATE
from .oca import OcaError

CONF_SPEAKERS = "speakers"  # serial numbers (unique ids) of the member speaker entries
CONF_MODEL = "model"


def _common(values: list[Any]) -> Any:
    """The value all speakers share, or None when they differ or one is unknown."""
    if not values or any(v is None for v in values) or len(set(values)) != 1:
        return None
    return values[0]


class SpeakerGroup:
    def __init__(self, hass: HomeAssistant, unique_id: str, name: str, serials: list[str], model: str) -> None:
        self._hass = hass
        self.serials = serials
        self.info = DeviceInfo(
            serial=unique_id,
            network_name="",
            name=name,
            manufacturer="ADAM Audio",
            model=f"{model} group".strip(),
            hw_version="",
        )
        self.host = name  # used in error messages

    def members(self) -> list[ASeriesSpeaker]:
        """The loaded member speakers (fewer than configured while one is not set up)."""
        out = []
        for entry in self._hass.config_entries.async_entries(DOMAIN):
            if (
                entry.unique_id in self.serials
                # Platforms are set up while the entry is still SETUP_IN_PROGRESS.
                and entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS)
                and isinstance(getattr(entry, "runtime_data", None), ASeriesSpeaker)
            ):
                out.append(entry.runtime_data)
        return out

    @property
    def available(self) -> bool:
        members = self.members()
        return len(members) == len(self.serials) and all(m.available for m in members)

    # --- combined state (read by the entities) -----------------------------------

    @staticmethod
    def _combine(dicts: list[dict[int, Any]]) -> dict[int, Any]:
        if not dicts:
            return {}
        keys = set().union(*dicts)
        combined = {k: _common([d.get(k) for d in dicts]) for k in keys}
        return {k: v for k, v in combined.items() if v is not None}

    @property
    def positions(self) -> dict[int, int]:
        return self._combine([m.positions for m in self.members()])

    @property
    def settings(self) -> dict[int, int]:
        return self._combine([m.settings for m in self.members()])

    @property
    def ranges(self) -> dict[int, tuple[int, int]]:
        """Range all speakers accept (the overlap; identical for the same model)."""
        members = self.members()
        if not members:
            return {}
        out = {}
        for ono in set.intersection(*(set(m.ranges) for m in members)):
            lows, highs = zip(*(m.ranges[ono] for m in members))
            out[ono] = (max(lows), min(highs))
        return out

    @property
    def asleep(self) -> bool | None:
        pos = self.positions.get(ONO_SLEEP)
        return None if pos is None else pos == 1

    @property
    def muted(self) -> bool | None:
        pos = self.positions.get(ONO_OUTPUT_MODE)
        return None if pos is None else pos == OUTPUT_MODE_MUTED

    # --- control: same call on all speakers ------------------------------------------

    async def _on_all(self, call: Callable[[ASeriesSpeaker], Any]) -> None:
        members = self.members()
        if len(members) != len(self.serials):
            raise OcaError(f"{self.host}: not all speakers of the group are set up")
        results = await asyncio.gather(*(call(m) for m in members), return_exceptions=True)
        errors = [r for r in results if isinstance(r, BaseException)]
        if errors:
            raise OcaError(f"{self.host}: {'; '.join(str(e) for e in errors)}")

    async def set_asleep(self, asleep: bool) -> None:
        await self._on_all(lambda m: m.set_asleep(asleep))

    async def set_muted(self, muted: bool) -> None:
        await self._on_all(lambda m: m.set_muted(muted))

    async def set_switch(self, ono: int, position: int) -> None:
        await self._on_all(lambda m: m.set_switch(ono, position))

    async def set_setting(self, ono: int, value: int) -> None:
        await self._on_all(lambda m: m.set_setting(ono, value))

    async def identify(self) -> None:
        await self._on_all(lambda m: m.identify())

    # --- updates --------------------------------------------------------------------

    def add_listener(self, cb: Callable[[], None]) -> Callable[[], None]:
        """Call `cb` whenever any speaker of the integration changes state or availability."""

        @callback
        def _changed() -> None:
            cb()

        return async_dispatcher_connect(self._hass, SIGNAL_SPEAKER_UPDATE, _changed)
