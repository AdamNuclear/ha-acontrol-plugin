"""ADAM Audio A Series speakers (AES70 / OCA) integration.

Two kinds of config entries:
- a speaker (data: host, port): one AES70 session to one speaker;
- a group (data: speakers, model): a virtual device controlling two or more speaker
  entries together. Members edited later via the options flow are kept in options.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .aseries import ASeriesSpeaker
from .const import SIGNAL_SPEAKER_UPDATE
from .oca import DEFAULT_PORT, OcaError
from .group import CONF_MODEL, CONF_SPEAKERS, SpeakerGroup
from .resolve import make_resolver

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.NUMBER, Platform.SELECT, Platform.SWITCH]

type AdamAudioConfigEntry = ConfigEntry[ASeriesSpeaker | SpeakerGroup]


async def async_setup_entry(hass: HomeAssistant, entry: AdamAudioConfigEntry) -> bool:
    if CONF_SPEAKERS in entry.data:
        members = entry.options.get(CONF_SPEAKERS, entry.data[CONF_SPEAKERS])
        entry.runtime_data = SpeakerGroup(
            hass, entry.unique_id, entry.title, list(members), entry.data.get(CONF_MODEL, "")
        )
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        return True

    speaker = ASeriesSpeaker(
        entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT), resolver=make_resolver(hass)
    )
    try:
        await speaker.start()
    except OcaError as err:
        raise ConfigEntryNotReady(f"Speaker at {entry.data[CONF_HOST]} is not reachable") from err

    entry.runtime_data = speaker
    # Let groups follow this speaker.
    entry.async_on_unload(speaker.add_listener(lambda: async_dispatcher_send(hass, SIGNAL_SPEAKER_UPDATE)))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_dispatcher_send(hass, SIGNAL_SPEAKER_UPDATE)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AdamAudioConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and isinstance(entry.runtime_data, ASeriesSpeaker):
        await entry.runtime_data.stop()
        async_dispatcher_send(hass, SIGNAL_SPEAKER_UPDATE)
    return unloaded
