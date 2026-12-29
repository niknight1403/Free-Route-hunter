"""SSRF-Schutz und Transport-Politik: HTTPS, Allowlist, IP-Pinning."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from .errors import PolicyError

Resolver = Callable[[str, int], Sequence[str]]

BLOCKED_HOSTNAMES = frozenset(
    {"localhost", "metadata.google.internal", "metadata", "instance-data"}
)


@dataclass(frozen=True, slots=True)
class PinnedTarget:
    url: str
    scheme: str
    host: str
    port: int
    path: str
    ip: str


def _default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)
    return addresses


def is_public_ip(value: str) -> bool:
    """True nur fuer global routbare Adressen."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return not (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )


def _host_allowed(host: str, allowed_hosts: Iterable[str]) -> bool:
    allowlist = [entry.lower() for entry in allowed_hosts]
    if not allowlist:
        return True
    hostname = host.lower().rstrip(".")
    for entry in allowlist:
        if entry == hostname:
            return True
        if entry.startswith("*.") and hostname.endswith(entry[1:]):
            return True
    return False


def _literal_ip(host: str) -> str | None:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return None
    return host


def assert_safe_url(
    url: str,
    *,
    allowed_hosts: Iterable[str] = (),
    require_tls: bool = True,
    block_private: bool = True,
    resolver: Resolver | None = None,
) -> PinnedTarget:
    """Validiert eine Outbound-URL und liefert das zu pinnende Ziel."""
    if not url or not isinstance(url, str):
        raise PolicyError("endpoint URL is empty")

    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme not in ("https", "http"):
        raise PolicyError(f"unsupported URL scheme: {scheme or '(none)'}")
    if require_tls and scheme != "https":
        raise PolicyError(f"plain HTTP is not allowed for outbound route: {urlsplit(url).hostname}")

    if parts.username or parts.password or "@" in parts.netloc:
        raise PolicyError("credentials in URL are not allowed")

    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise PolicyError("endpoint URL has no host")
    if any(ord(char) < 32 for char in host):
        raise PolicyError("endpoint host contains control characters")
    if host in BLOCKED_HOSTNAMES:
        raise PolicyError(f"blocked hostname: {host}")
    if not _host_allowed(host, allowed_hosts):
        raise PolicyError(f"host not in allowlist: {host}")

    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise PolicyError(f"invalid port in URL: {url}") from exc
    if not 0 < port < 65_536:
        raise PolicyError(f"invalid port: {port}")

    literal = _literal_ip(host)
    if literal is not None:
        if block_private and not is_public_ip(literal):
            raise PolicyError(f"non-public IP is blocked: {literal}")
        addresses = [literal]
    else:
        resolve = resolver or _default_resolver
        try:
            addresses = list(resolve(host, port))
        except OSError as exc:
            raise PolicyError(f"DNS resolution failed for {host}: {exc}") from exc
        if not addresses:
            raise PolicyError(f"DNS resolution returned no address for {host}")

    if block_private:
        for address in addresses:
            if not is_public_ip(address):
                raise PolicyError(f"host {host} resolves to non-public address {address}")

    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"

    return PinnedTarget(
        url=url,
        scheme=scheme,
        host=host,
        port=port,
        path=path,
        ip=addresses[0],
    )
