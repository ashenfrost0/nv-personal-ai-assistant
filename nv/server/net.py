"""Which addresses N-V Core listens on: loopback + private LAN + Tailscale (100.64/10). Never 0.0.0.0 / public IPs."""
from __future__ import annotations

import ipaddress
import socket

import psutil

TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def is_allowed_client(host: str | None) -> bool:
    """Clients we accept on the device socket: loopback, private LAN, Tailscale."""
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip in TAILSCALE_NET


def bind_addresses(include_lan: bool = True) -> list[str]:
    addrs = ["127.0.0.1"]
    if not include_lan:
        return addrs
    for ifname, items in psutil.net_if_addrs().items():
        stats = psutil.net_if_stats().get(ifname)
        if stats and not stats.isup:
            continue
        for a in items:
            if a.family != socket.AF_INET:
                continue
            ip = ipaddress.ip_address(a.address)
            if ip.is_loopback or ip.is_link_local:
                continue
            if (ip.is_private or ip in TAILSCALE_NET) and a.address not in addrs:
                if ifname.lower().startswith("vethernet"):  # skip Hyper-V/WSL virtual switches
                    continue
                addrs.append(a.address)
    return addrs


def make_sockets(addrs: list[str], port: int) -> list[socket.socket]:
    socks = []
    for ip in addrs:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((ip, port))
        except OSError:
            s.close()
            continue
        s.set_inheritable(True)
        socks.append(s)
    return socks


def tailscale_ip() -> str | None:
    for items in psutil.net_if_addrs().values():
        for a in items:
            if a.family == socket.AF_INET and ipaddress.ip_address(a.address) in TAILSCALE_NET:
                return a.address
    return None
