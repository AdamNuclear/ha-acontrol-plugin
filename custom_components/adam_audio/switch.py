"""Power switch: on = awake, off = sleep (the speaker's network standby)."""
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
    async_add_entities([AdamAudioPowerSwitch(entry.runtime_data)])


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
