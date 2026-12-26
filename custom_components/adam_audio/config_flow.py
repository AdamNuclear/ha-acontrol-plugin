"""Config flow.

- zeroconf: Home Assistant discovers `_oca._udp` ASeries-* services by itself.
- user: "Add integration" scans the network and offers the speakers found that
  are not configured yet; manual IP entry is only a fallback.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import voluptuous as vol
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

from homeassistant.components import zeroconf
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from .aseries import ASeriesSpeaker, DeviceInfo
from .const import DOMAIN
from .oca import DEFAULT_PORT, OcaError

_LOGGER = logging.getLogger(__name__)

SERVICE_TYPE = "_oca._udp.local."
NAME_PREFIX = "aseries-"
BROWSE_SECONDS = 3
CONF_DEVICE = "device"
MANUAL = "manual"


class AdamAudioConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._host: str | None = None
        self._port: int = DEFAULT_PORT
        self._info: DeviceInfo | None = None
        self._found: dict[str, tuple[str, int, DeviceInfo]] = {}

    # --- user initiated ----------------------------------------------------------

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            choice = user_input[CONF_DEVICE]
            if choice == MANUAL:
                return await self.async_step_manual()
            host, port, info = self._found[choice]
            await self.async_set_unique_id(info.serial, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            return self._create(info, host, port)

        self._found = await self._scan()
        if not self._found:
            return await self.async_step_manual()

        options = {
            serial: f"{info.name} ({info.model}, {host})"
            for serial, (host, _, info) in sorted(self._found.items(), key=lambda kv: kv[1][2].name)
        }
        options[MANUAL] = "Enter IP address manually"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_DEVICE): vol.In(options)}),
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            port = user_input.get(CONF_PORT, DEFAULT_PORT)
            try:
                info = await ASeriesSpeaker.probe(host, port)
            except (OcaError, OSError) as err:
                _LOGGER.debug("Probe of %s failed: %s", host, err)
                errors["base"] = "cannot_connect"
            else:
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

    async def _scan(self) -> dict[str, tuple[str, int, DeviceInfo]]:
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

        async def resolve(name: str) -> tuple[str, int] | None:
            info = AsyncServiceInfo(SERVICE_TYPE, name)
            if not await info.async_request(aiozc.zeroconf, 3000):
                return None
            addresses = info.parsed_addresses(IPVersion.V4Only)
            return (addresses[0], info.port or DEFAULT_PORT) if addresses else None

        configured = self._async_current_ids(include_ignore=False)

        async def probe(name: str) -> tuple[str, int, DeviceInfo] | None:
            target = await resolve(name)
            if target is None:
                return None
            try:
                info = await ASeriesSpeaker.probe(*target)
            except (OcaError, OSError) as err:
                _LOGGER.debug("Probe of %s at %s failed: %s", name, target[0], err)
                return None
            return None if info.serial in configured else (*target, info)

        results = await asyncio.gather(*(probe(n) for n in names))
        _LOGGER.debug("Scan found %s, unconfigured: %s", sorted(names), [r[2].name for r in results if r])
        return {r[2].serial: r for r in results if r}

    # --- zeroconf discovery --------------------------------------------------------

    async def async_step_zeroconf(self, discovery_info: ZeroconfServiceInfo) -> ConfigFlowResult:
        host = str(discovery_info.ip_address)
        port = discovery_info.port or DEFAULT_PORT
        try:
            info = await ASeriesSpeaker.probe(host, port)
        except (OcaError, OSError):
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(info.serial)
        # Already set up: just follow a changed IP address.
        self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_PORT: port})

        self._host, self._port, self._info = host, port, info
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

    def _create(self, info: DeviceInfo, host: str, port: int) -> ConfigFlowResult:
        return self.async_create_entry(
            title=f"{info.model} {info.name}",
            data={CONF_HOST: host, CONF_PORT: port},
        )
