"""Config flow.

- zeroconf: Home Assistant discovers `_oca._udp` ASeries-* services by itself.
- user: "Add integration" scans the network and offers the speakers found that
  are not configured yet; manual entry is only a fallback. Once two or more
  speakers are configured it first asks whether to add a speaker or create a
  group (a virtual device controlling two or more speakers together, see group.py).
- options (groups only): change which speakers belong to the group.

Entries store the speaker's mDNS hostname (e.g. "ASeries-481382.local") rather
than its IP, so DHCP changes do not break them; the name is resolved on every
connect (see resolve.py).
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any

import voluptuous as vol
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

from homeassistant.components import zeroconf
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .aseries import ASeriesSpeaker, DeviceInfo
from .const import DOMAIN
from .group import CONF_MODEL, CONF_SPEAKERS
from .oca import DEFAULT_PORT, OcaError
from .resolve import is_mdns_name, make_resolver

_LOGGER = logging.getLogger(__name__)

SERVICE_TYPE = "_oca._udp.local."
NAME_PREFIX = "aseries-"
BROWSE_SECONDS = 3
CONF_DEVICE = "device"
MANUAL = "manual"


def _hostname(server: str | None) -> str | None:
    """'ASeries-481382.local.' -> 'ASeries-481382.local'."""
    return server.rstrip(".") if server else None


def _speaker_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Configured speakers (not groups, not ignored)."""
    return [
        e for e in hass.config_entries.async_entries(DOMAIN, include_ignore=False)
        if CONF_HOST in e.data and e.unique_id
    ]


def _members_selector(hass: HomeAssistant) -> SelectSelector:
    """Checkbox list of the configured speakers."""
    options = [
        SelectOptionDict(value=e.unique_id, label=e.title)
        for e in sorted(_speaker_entries(hass), key=lambda e: e.title)
    ]
    return SelectSelector(SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.LIST))


def _validate_members(hass: HomeAssistant, members: list[str], exclude_entry_id: str | None = None) -> str | None:
    """Error key for an invalid member selection, or None."""
    if len(set(members)) < 2:
        return "too_few_speakers"
    for entry in hass.config_entries.async_entries(DOMAIN, include_ignore=False):
        if CONF_SPEAKERS in entry.data and entry.entry_id != exclude_entry_id:
            existing = entry.options.get(CONF_SPEAKERS, entry.data[CONF_SPEAKERS])
            if set(existing) == set(members):
                return "group_exists"
    return None


def _common_model(hass: HomeAssistant, members: list[str]) -> str:
    """The members' model if they all share it (e.g. "A7V"), else "A Series"."""
    models = {
        e.runtime_data.info.model
        for e in _speaker_entries(hass)
        if e.unique_id in members
        and isinstance(getattr(e, "runtime_data", None), ASeriesSpeaker)
        and e.runtime_data.info
    }
    return models.pop() if len(models) == 1 else "A Series"


class AdamAudioConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> GroupOptionsFlow:
        return GroupOptionsFlow()

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        return CONF_SPEAKERS in config_entry.data

    def __init__(self) -> None:
        self._host: str | None = None
        self._address: str | None = None
        self._port: int = DEFAULT_PORT
        self._info: DeviceInfo | None = None
        # serial -> (host to store, current IP, port, info)
        self._found: dict[str, tuple[str, str, int, DeviceInfo]] = {}

    # --- user initiated ----------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if len(_speaker_entries(self.hass)) >= 2:
            return self.async_show_menu(step_id="user", menu_options=["speaker", "group"])
        return await self.async_step_speaker()

    async def async_step_speaker(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input[CONF_DEVICE]
            if choice == MANUAL:
                return await self.async_step_manual()
            host, _, port, info = self._found[choice]
            await self.async_set_unique_id(info.serial, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self._create(info, host, port)

        self._found = await self._scan()
        if not self._found:
            return await self.async_step_manual()

        options = {
            serial: f"{info.name} ({info.model}, {host}, {address})"
            for serial, (host, address, _, info) in sorted(
                self._found.items(), key=lambda kv: kv[1][3].name
            )
        }
        options[MANUAL] = "Enter address manually"
        return self.async_show_form(
            step_id="speaker",
            data_schema=vol.Schema({vol.Required(CONF_DEVICE): vol.In(options)}),
        )

    async def async_step_group(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            members = sorted(set(user_input[CONF_SPEAKERS]))
            if error := _validate_members(self.hass, members):
                errors["base"] = error
            else:
                await self.async_set_unique_id(f"group_{uuid.uuid4().hex}")
                model = _common_model(self.hass, members)
                return self.async_create_entry(
                    title=user_input.get(CONF_NAME) or f"{model} group",
                    data={CONF_SPEAKERS: members, CONF_MODEL: model},
                )

        return self.async_show_form(
            step_id="group",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(
                    {
                        vol.Required(CONF_SPEAKERS): _members_selector(self.hass),
                        vol.Optional(CONF_NAME): str,
                    }
                ),
                user_input,
            ),
            errors=errors,
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input.get(CONF_PORT, DEFAULT_PORT)
            resolver = make_resolver(self.hass)
            try:
                address = await resolver(host)
                info = await ASeriesSpeaker.probe(address, port)
            except (OcaError, OSError, LookupError) as err:
                _LOGGER.debug("Probe of %s failed: %s", host, err)
                errors["base"] = "cannot_connect"
            else:
                host = await self._prefer_mdns_name(host, address, info)
                await self.async_set_unique_id(info.serial, raise_on_progress=False)
                self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})
                return self._create(info, host, port)

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_HOST): str,
                    vol.Optional(CONF_PORT, default=DEFAULT_PORT): vol.All(int, vol.Range(1, 65535)),
                }
            ),
            errors=errors,
        )

    async def _prefer_mdns_name(self, host: str, address: str, info: DeviceInfo) -> str:
        """If an IP was entered, store the speaker's mDNS name instead when it resolves to that IP."""
        if is_mdns_name(host) or not info.network_name:
            return host
        candidate = f"{info.network_name}.local"
        try:
            if await make_resolver(self.hass)(candidate) == address:
                return candidate
        except (OSError, LookupError):
            pass
        return host

    async def _scan(self) -> dict[str, tuple[str, str, int, DeviceInfo]]:
        """Browse mDNS for A-Series speakers and probe the unconfigured ones."""
        aiozc = await zeroconf.async_get_async_instance(self.hass)
        names: set[str] = set()

        def on_change(
            zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange
        ) -> None:
            if state_change is not ServiceStateChange.Removed and name.lower().startswith(NAME_PREFIX):
                names.add(name)

        browser = AsyncServiceBrowser(aiozc.zeroconf, SERVICE_TYPE, handlers=[on_change])
        try:
            await asyncio.sleep(BROWSE_SECONDS)
        finally:
            await browser.async_cancel()

        configured = self._async_current_ids(include_ignore=False)
        configured_hosts = self._configured_hosts()

        async def probe(name: str) -> tuple[str, str, int, DeviceInfo] | None:
            si = AsyncServiceInfo(SERVICE_TYPE, name)
            if not await si.async_request(aiozc.zeroconf, 3000):
                return None
            addresses = si.parsed_addresses(IPVersion.V4Only)
            if not addresses:
                return None
            address, port = addresses[0], si.port or DEFAULT_PORT
            hostname = _hostname(si.server)
            # Speakers accept only two sessions; don't spend one on a speaker we already have.
            if address in configured_hosts or (hostname and hostname.lower() in configured_hosts):
                return None
            try:
                info = await ASeriesSpeaker.probe(address, port)
            except (OcaError, OSError) as err:
                _LOGGER.debug("Probe of %s at %s failed: %s", name, address, err)
                return None
            if info.serial in configured:
                return None
            return (hostname or address, address, port, info)

        results = await asyncio.gather(*(probe(n) for n in names))
        _LOGGER.debug("Scan found %s, unconfigured: %s", sorted(names), [r[3].name for r in results if r])
        return {r[3].serial: r for r in results if r}

    # --- zeroconf discovery --------------------------------------------------------

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        address = str(discovery_info.ip_address)
        host = _hostname(discovery_info.hostname) or address
        port = discovery_info.port or DEFAULT_PORT

        # Known speaker: settle it without connecting (speakers accept only two
        # sessions, and Home Assistant already holds one). Entries still stored
        # by IP are switched to the mDNS name.
        for entry in self._async_current_entries(include_ignore=False):
            stored = str(entry.data.get(CONF_HOST, "")).lower()
            if stored in (host.lower(), address):
                if stored != host.lower():
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_HOST: host, CONF_PORT: port}
                    )
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_abort(reason="already_configured")

        try:
            info = await ASeriesSpeaker.probe(address, port)
        except (OcaError, OSError):
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(info.serial)
        # Already set up: switch it to the mDNS name (e.g. entries added by IP).
        self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})

        self._host, self._address, self._port, self._info = host, address, port, info
        self.context["title_placeholders"] = {"name": info.name}
        return await self.async_step_zeroconf_confirm()

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._info is not None and self._host is not None
        if user_input is not None:
            return self._create(self._info, self._host, self._port)
        self._set_confirm_only()
        return self.async_show_form(
            step_id="zeroconf_confirm",
            description_placeholders={
                "name": self._info.name,
                "model": self._info.model,
                "host": self._host,
            },
        )

    def _configured_hosts(self) -> set[str]:
        return {
            str(e.data.get(CONF_HOST, "")).lower()
            for e in self._async_current_entries(include_ignore=False)
        }

    def _create(self, info: DeviceInfo, host: str, port: int) -> ConfigFlowResult:
        return self.async_create_entry(
            title=f"{info.model} {info.name}",
            data={CONF_HOST: host, CONF_PORT: port},
        )


class GroupOptionsFlow(OptionsFlowWithReload):
    """Change the speakers of a group; the entry is reloaded afterwards."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self.config_entry
        if user_input is not None:
            members = sorted(set(user_input[CONF_SPEAKERS]))
            if error := _validate_members(self.hass, members, exclude_entry_id=entry.entry_id):
                errors["base"] = error
            else:
                return self.async_create_entry(data={CONF_SPEAKERS: members})

        current = entry.options.get(CONF_SPEAKERS, entry.data[CONF_SPEAKERS])
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_SPEAKERS): _members_selector(self.hass)}),
                user_input or {CONF_SPEAKERS: current},
            ),
            errors=errors,
        )
