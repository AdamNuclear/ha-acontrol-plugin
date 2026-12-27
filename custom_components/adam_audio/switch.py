"""Switches: power (on = awake, off = sleep, the speaker's network standby) and mute."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AdamAudioConfigEntry
from .entity import AdamAudioEntity
from .oca import OcaError


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AdamAudioConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    speaker = entry.runtime_data
    async_add_entities([AdamAudioPowerSwitch(speaker), AdamAudioMuteSwitch(speaker)])


class AdamAudioPowerSwitch(AdamAudioEntity, SwitchEntity):
    _attr_translation_key = "power"
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, speaker) -> None:
        super().__init__(speaker, "power")

    @property
    def is_on(self) -> bool | None:
        if self.speaker.asleep is None:
            return None
        return not self.speaker.asleep

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_asleep(False)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_asleep(True)

    async def _set_asleep(self, asleep: bool) -> None:
        try:
            await self.speaker.set_asleep(asleep)
        except OcaError as err:
            raise HomeAssistantError(f"Could not switch {self.speaker.host}: {err}") from err


class AdamAudioMuteSwitch(AdamAudioEntity, SwitchEntity):
    _attr_translation_key = "mute"
    _attr_device_class = SwitchDeviceClass.SWITCH

    def __init__(self, speaker) -> None:
        super().__init__(speaker, "mute")

    @property
    def is_on(self) -> bool | None:
        return self.speaker.muted

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set_muted(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set_muted(False)

    async def _set_muted(self, muted: bool) -> None:
        try:
            await self.speaker.set_muted(muted)
        except OcaError as err:
            raise HomeAssistantError(f"Could not set mute on {self.speaker.host}: {err}") from err
