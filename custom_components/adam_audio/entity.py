"""Base entity for ADAM Audio speakers."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .aseries import ASeriesSpeaker
from .const import DOMAIN
from .group import SpeakerGroup


class AdamAudioEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, speaker: ASeriesSpeaker | SpeakerGroup, key: str) -> None:
        self.speaker = speaker
        info = speaker.info
        assert info is not None  # filled in before the first successful connect
        self._attr_unique_id = f"{info.serial}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, info.serial)},
            name=info.name,
            manufacturer=info.manufacturer,
            model=info.model,
            hw_version=info.hw_version or None,
            # A group's "serial" is its unique id, not a device serial number.
            serial_number=None if isinstance(speaker, SpeakerGroup) else info.serial,
        )

    @property
    def available(self) -> bool:
        return self.speaker.available

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.speaker.add_listener(self.async_write_ha_state))
