"""Identify button: blinks the speaker's front LED (A Control's "Locate")."""
from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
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
    async_add_entities([AdamAudioIdentifyButton(entry.runtime_data)])


class AdamAudioIdentifyButton(AdamAudioEntity, ButtonEntity):
    _attr_device_class = ButtonDeviceClass.IDENTIFY
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, speaker) -> None:
        super().__init__(speaker, "identify")

    async def async_press(self) -> None:
        try:
            await self.speaker.identify()
        except OcaError as err:
            raise HomeAssistantError(f"Could not identify {self.speaker.host}: {err}") from err
