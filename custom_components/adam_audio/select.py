"""Select entities for the speakers' multi-position switches: voicing and input."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AdamAudioConfigEntry
from .aseries import (
    INPUT_RCA,
    INPUT_XLR,
    ONO_INPUT,
    ONO_VOICING,
    VOICING_EXT,
    VOICING_PURE,
    VOICING_UNR,
    ASeriesSpeaker,
)
from .entity import AdamAudioEntity
from .oca import OcaError


@dataclass(frozen=True, kw_only=True)
class AdamAudioSelectDescription(SelectEntityDescription):
    ono: int
    positions: dict[str, int]  # option -> switch position


SELECTS = (
    # Pure (flat), UNR (Uniform Natural Response) or Ext (Sonarworks profile stored on the speaker).
    AdamAudioSelectDescription(
        key="voicing",
        translation_key="voicing",
        # A main sound setting: shown under Controls, next to Power.
        ono=ONO_VOICING,
        positions={"pure": VOICING_PURE, "unr": VOICING_UNR, "ext": VOICING_EXT},
    ),
    AdamAudioSelectDescription(
        key="input",
        translation_key="input",
        entity_category=EntityCategory.CONFIG,
        ono=ONO_INPUT,
        positions={"rca": INPUT_RCA, "xlr": INPUT_XLR},
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AdamAudioConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(AdamAudioSelect(entry.runtime_data, d) for d in SELECTS)


class AdamAudioSelect(AdamAudioEntity, SelectEntity):
    entity_description: AdamAudioSelectDescription

    def __init__(self, speaker: ASeriesSpeaker, description: AdamAudioSelectDescription) -> None:
        super().__init__(speaker, description.key)
        self.entity_description = description
        self._attr_options = list(description.positions)
        self._options_by_position = {v: k for k, v in description.positions.items()}

    @property
    def current_option(self) -> str | None:
        return self._options_by_position.get(self.speaker.positions.get(self.entity_description.ono))

    async def async_select_option(self, option: str) -> None:
        d = self.entity_description
        try:
            await self.speaker.set_switch(d.ono, d.positions[option])
        except OcaError as err:
            raise HomeAssistantError(f"Could not set {d.key} on {self.speaker.host}: {err}") from err
