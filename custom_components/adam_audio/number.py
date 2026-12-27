"""Number entities: room adaptation EQ (bass, desk, presence, treble, in dB) and delay (ms)."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import EntityCategory, UnitOfSoundPressure, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AdamAudioConfigEntry
from .aseries import (
    ONO_DELAY,
    ONO_EQ_BASS,
    ONO_EQ_DESK,
    ONO_EQ_PRESENCE,
    ONO_EQ_TREBLE,
    ASeriesSpeaker,
)
from .entity import AdamAudioEntity
from .oca import OcaError


@dataclass(frozen=True, kw_only=True)
class AdamAudioNumberDescription(NumberEntityDescription):
    ono: int
    scale: float = 1  # entity value = raw speaker value * scale


def _eq(key: str, ono: int, db_per_step: float) -> AdamAudioNumberDescription:
    # Room adaptation of A Control's basic adaptation. The speaker counts in steps
    # (0 = flat); the dB size of a step differs per band (A Series manual, 4.1).
    return AdamAudioNumberDescription(
        key=f"eq_{key}",
        translation_key=f"eq_{key}",
        entity_category=EntityCategory.CONFIG,
        native_step=db_per_step,
        native_unit_of_measurement=UnitOfSoundPressure.DECIBEL,
        mode=NumberMode.SLIDER,
        ono=ono,
        scale=db_per_step,
    )


NUMBERS = (
    _eq("bass", ONO_EQ_BASS, 2),  # +2, 0, -2, -4 dB
    _eq("desk", ONO_EQ_DESK, 2),  # 0, -2, -4 dB
    _eq("presence", ONO_EQ_PRESENCE, 1),  # +1, 0, -1 dB
    _eq("treble", ONO_EQ_TREBLE, 1.5),  # +1.5, 0, -1.5 dB
    AdamAudioNumberDescription(
        key="delay",
        translation_key="delay",
        entity_category=EntityCategory.CONFIG,
        native_step=0.1,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        mode=NumberMode.BOX,
        ono=ONO_DELAY,
        scale=0.1,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AdamAudioConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(AdamAudioNumber(entry.runtime_data, d) for d in NUMBERS)


class AdamAudioNumber(AdamAudioEntity, NumberEntity):
    entity_description: AdamAudioNumberDescription

    def __init__(self, speaker: ASeriesSpeaker, description: AdamAudioNumberDescription) -> None:
        super().__init__(speaker, description.key)
        self.entity_description = description

    def _scaled(self, raw: int) -> float:
        return round(raw * self.entity_description.scale, 1)

    # The range comes from the speaker; it is read on connect, before entities are added.
    @property
    def native_min_value(self) -> float:
        return self._scaled(self.speaker.ranges.get(self.entity_description.ono, (0, 0))[0])

    @property
    def native_max_value(self) -> float:
        return self._scaled(self.speaker.ranges.get(self.entity_description.ono, (0, 0))[1])

    @property
    def native_value(self) -> float | None:
        raw = self.speaker.settings.get(self.entity_description.ono)
        return None if raw is None else self._scaled(raw)

    async def async_set_native_value(self, value: float) -> None:
        d = self.entity_description
        try:
            await self.speaker.set_setting(d.ono, round(value / d.scale))
        except OcaError as err:
            raise HomeAssistantError(f"Could not set {d.key} on {self.speaker.host}: {err}") from err
