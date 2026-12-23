"""Whose addresses Phone link answers, and the addresses a phone can reach this computer at. Nothing here sends anything or
looks a name up."""
import ipaddress
import os
import socket
import sys

from . import store

MOST_ADDED = 16                 # networks a person may add in config.json: {"phone": {"networks": ["10.147.17.0/24"]}}


def _networks(*texts):
    return [ipaddress.ip_network(text) for text in texts]


_HOME = _networks("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")
_THIS_COMPUTER = _networks("127.0.0.0/8", "::1/128")
_SHARED = _networks("100.64.0.0/10")                    # Tailscale's, but internet providers give these to customers too
_TAILSCALE = _networks("fd7a:115c:a1e0::/48")           # Tailscale's alone


def _address(text):
    """The address this text is, without its zone, or None. An IPv4 address written as IPv6 is an IPv4 address."""
    try:
        found = ipaddress.ip_address(str(text).split("%")[0])
    except ValueError:
        return None
    return getattr(found, "ipv4_mapped", None) or found


def _inside(address, networks):
    return any(address.version == network.version and address in network for network in networks)


def own_networks():
    """The networks whose addresses are answered: private ones, this computer itself, Tailscale's when it runs here, and up
    to 16 the person added, each of them private too. A public one is never among them."""
    about = store.config().get("phone")
    texts = about.get("networks") if isinstance(about, dict) else None
    added = []
    for text in texts if isinstance(texts, list) else []:
        try:
            network = ipaddress.ip_network(str(text), strict=False)
        except ValueError:
            continue
        if any(network.version == own.version and network.subnet_of(own) for own in _HOME + _SHARED):
            added.append(network)
    return _HOME + _THIS_COMPUTER + (_SHARED if _tailscale_runs() else []) + added[:MOST_ADDED]


def is_own(text, networks):
    """Is this address in one of these networks?"""
    address = _address(text)
    return address is not None and _inside(address, networks)


def household(text):
    """What the limits for one address count: an IPv4 address, or the /64 an IPv6 address is in, which one device can fill."""
    address = _address(text)
    if address is None or address.version == 4:
        return str(address or text)
    return str(ipaddress.ip_network((address, 64), strict=False))


def addresses():
    """Where a phone can reach this computer, for the QR code, at most 8: home addresses, then Tailscale's or another VPN's,
    then IPv6."""
    networks, found = own_networks(), []
    for text in _this_computers():
        address = _address(text)
        if address and address not in found and _inside(address, networks) and not (
                address.is_loopback or address.is_link_local):
            found.append(address)
    return [str(one) for one in sorted(found, key=lambda one: (one.version, _inside(one, _SHARED + _TAILSCALE)))][:8]


def _tailscale_runs():
    """Does this computer run Tailscale? It has a network named for it, or an address only Tailscale gives."""
    try:
        names = [name.lower() for _, name in socket.if_nameindex()]
    except (OSError, AttributeError):
        names = []
    found = filter(None, map(_address, _this_computers()))
    return any("tailscale" in name for name in names) or any(_inside(address, _TAILSCALE) for address in found)


def _this_computers():
    """This computer's own addresses: from the system's lists on Linux, and the ones it would use to reach a few places
    (choosing a way there sends nothing)."""
    found = _linux_lists() if sys.platform.startswith("linux") else []
    for kind, target in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET, "100.100.100.100"),
                         (socket.AF_INET6, "2001:db8::1"), (socket.AF_INET6, "fd7a:115c:a1e0::53")):
        try:
            with socket.socket(kind, socket.SOCK_DGRAM) as way:
                way.connect((target, 9))
                found.append(way.getsockname()[0])
        except OSError:
            pass
    return found


def _linux_lists():
    found, last = [], None
    for line in _lines("/proc/net/fib_trie"):
        if line.startswith("|--"):
            last = line[3:].strip()
        elif "/32 host LOCAL" in line and last:
            found.append(last)
    for line in _lines("/proc/net/if_inet6"):
        found.append(":".join(line[at:at + 4] for at in range(0, 32, 4)))
    return found


def _lines(file_path):
    if not os.path.exists(file_path):
        return []
    with open(file_path, encoding="utf-8") as file:
        return [line.strip() for line in file]
