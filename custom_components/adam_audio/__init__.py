"""ADAM Audio A Series speakers (AES70 / OCA) integration."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady

from .aseries import ASeriesSpeaker
from .oca import DEFAULT_PORT, OcaError
from .resolve import make_resolver

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.NUMBER, Platform.SELECT, Platform.SWITCH]

type AdamAudioConfigEntry = ConfigEntry[ASeriesSpeaker]


async def async_setup_entry(hass: HomeAssistant, entry: AdamAudioConfigEntry) -> bool:
    speaker = ASeriesSpeaker(
        entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT), resolver=make_resolver(hass)
    )
    try:
        await speaker.start()
    except OcaError as err:
        raise ConfigEntryNotReady(f"Speaker at {entry.data[CONF_HOST]} is not reachable") from err

    entry.runtime_data = speaker
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AdamAudioConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.stop()
    return unloaded
