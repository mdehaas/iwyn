#!/usr/bin/env python3
"""Ways to see devices: the kernel's neighbour table, arpwatch's data files and an active ARP scan"""

import ipaddress
import logging
import re
import socket
import struct
import subprocess
import threading
import time
from collections import Counter, namedtuple
from datetime import datetime, timezone

from common import normalize_mac, to_db, utcnow

logger = logging.getLogger(__name__)

ETH_P_ARP = 0x0806
PACKETS_PER_SECOND = 200
MAX_ADDRESSES = 4096
# One device answering for more addresses than this is a router doing proxy ARP
MAX_ADDRESSES_PER_MAC = 32

Interface = namedtuple("Interface", "name ip network mac")
# seen_at: UTC text as stored in the database
Sighting = namedtuple("Sighting", "ip mac interface seen_at")


def get_interface(name):
    """Address details of a monitored interface, or None if it has no IPv4 address"""
    result = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", name],
                            capture_output=True, text=True, timeout=5)
    match = re.search(r"inet (\S+)", result.stdout)
    if not match:
        return None
    address = ipaddress.ip_interface(match.group(1))
    with open(f"/sys/class/net/{name}/address") as file:
        mac = file.read().strip()
    return Interface(name, str(address.ip), address.network, mac)


def belongs(ip, name, interfaces):
    """False for unusable addresses and for addresses of another monitored network"""
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if address.is_link_local or address.is_unspecified or address.is_loopback or address.is_multicast:
        return False
    return not any(address in i.network for i in interfaces if i.name != name)


def read_neighbours(interfaces):
    """Devices this server talked to just now; stale entries may be long gone and are skipped"""
    result = subprocess.run(["ip", "-4", "neigh", "show"], capture_output=True, text=True, timeout=5)
    return parse_neighbours(result.stdout, interfaces, to_db(utcnow()))


def parse_neighbours(text, interfaces, now):
    names = {i.name for i in interfaces}
    sightings = []
    for line in text.splitlines():
        match = re.match(r"(\S+) dev (\S+) lladdr (\S+) .*\bREACHABLE\b", line)
        if match and match.group(2) in names:
            ip, name, mac = match.groups()
            mac = normalize_mac(mac)
            if mac and belongs(ip, name, interfaces):
                sightings.append(Sighting(ip, mac, name, now))
    return sightings


def parse_arpwatch(text, name, interfaces):
    """arpwatch's data file: MAC, IP, time last seen (epoch), short hostname"""
    sightings = []
    newest = time.time() + 60
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or not parts[2].isdigit() or not 0 < int(parts[2]) < newest:
            continue
        mac = normalize_mac(parts[0])
        if mac and belongs(parts[1], name, interfaces):
            seen_at = datetime.fromtimestamp(int(parts[2]), timezone.utc)
            sightings.append(Sighting(parts[1], mac, name, to_db(seen_at)))
    return sightings


def arp_request(interface, target):
    sender = bytes.fromhex(interface.mac.replace(":", ""))
    return (b"\xff" * 6 + sender + struct.pack("!H", ETH_P_ARP)
            + struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1)
            + sender + socket.inet_aton(interface.ip) + b"\0" * 6 + socket.inet_aton(target))


def parse_arp(frame):
    """(ip, mac) of the sender of an ARP packet, or None"""
    if len(frame) < 42 or frame[12:20] != struct.pack("!HHHBB", ETH_P_ARP, 1, 0x0800, 6, 4):
        return None
    mac = normalize_mac(":".join(f"{byte:02x}" for byte in frame[22:28]))
    return (socket.inet_ntoa(frame[28:32]), mac) if mac else None


def scan(interface, known_ips=()):
    """Ask every address on the network who has it; known devices get a second chance"""
    if interface.network.num_addresses > MAX_ADDRESSES:
        logger.warning(f"{interface.name}: {interface.network} is too large to scan")
        return []
    found = set()
    stop = threading.Event()

    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ARP)) as sock:
        sock.bind((interface.name, ETH_P_ARP))
        sock.settimeout(0.2)

        def receive():
            while not stop.is_set():
                try:
                    sender = parse_arp(sock.recv(128))
                except TimeoutError:
                    continue
                except OSError:
                    return
                if sender and sender[1] != interface.mac:
                    address = ipaddress.IPv4Address(sender[0])
                    if address in interface.network:
                        found.add(sender)

        receiver = threading.Thread(target=receive, daemon=True)
        receiver.start()
        try:
            def ask(targets):
                for target in targets:
                    sock.send(arp_request(interface, target))
                    time.sleep(1 / PACKETS_PER_SECOND)
                time.sleep(1.5)

            ask(str(ip) for ip in interface.network.hosts() if str(ip) != interface.ip)
            answered = {ip for ip, _ in found}
            ask([ip for ip in known_ips if ip not in answered and ip != interface.ip
                 and ipaddress.IPv4Address(ip) in interface.network])
        finally:
            stop.set()
            receiver.join(timeout=2)

    per_mac = Counter(mac for _, mac in found)
    for mac, count in per_mac.items():
        if count > MAX_ADDRESSES_PER_MAC:
            logger.warning(f"{interface.name}: ignoring {mac}, it answers for {count} addresses")
    now = to_db(utcnow())
    return [Sighting(ip, mac, interface.name, now) for ip, mac in sorted(found)
            if per_mac[mac] <= MAX_ADDRESSES_PER_MAC]
