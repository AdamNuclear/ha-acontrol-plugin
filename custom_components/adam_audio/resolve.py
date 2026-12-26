"""Resolve a configured host (IP, mDNS name or DNS name) to an IPv4 address."""
from __future__ import annotations

import ipaddress
import socket

from zeroconf import AddressResolverIPv4

from homeassistant.components import zeroconf
from homeassistant.core import HomeAssistant

from .aseries import Resolver

MDNS_TIMEOUT_MS = 3000


def is_mdns_name(host: str) -> bool:
    return host.rstrip(".").lower().endswith(".local")


def make_resolver(hass: HomeAssistant) -> Resolver:
    async def resolve(host: str) -> str:
        try:
            ipaddress.ip_address(host)
            return host
        except ValueError:
            pass

        if is_mdns_name(host):
            # Home Assistant OS / containers usually cannot resolve .local through
            # the system resolver, so ask Home Assistant's shared zeroconf instance.
            aiozc = await zeroconf.async_get_async_instance(hass)
            resolver = AddressResolverIPv4(host.rstrip(".") + ".")
            if await resolver.async_request(aiozc.zeroconf, MDNS_TIMEOUT_MS):
                if addresses := resolver.parsed_addresses():
                    return addresses[0]

        # Plain DNS name, or mDNS that zeroconf could not answer.
        infos = await hass.loop.getaddrinfo(host, None, family=socket.AF_INET, type=socket.SOCK_DGRAM)
        if not infos:
            raise LookupError(f"cannot resolve {host}")
        return infos[0][4][0]

    return resolve
