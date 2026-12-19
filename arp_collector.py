#!/usr/bin/env python3
"""
IWYN Collector
Combines everything that shows which devices are on the network and stores it per device (MAC address)
"""

import logging
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import alerts
import netscan
from common import database, from_db, init_db, is_private_mac, real_hostname, to_db, utcnow, vendor

logger = logging.getLogger(__name__)

DATA_DIR = "/var/lib/arpwatch"
POLL_SECONDS = 30
# Two devices using one address within this time is a conflict, not a replacement
CONFLICT_WINDOW = timedelta(minutes=15)
# An older first sighting (from arpwatch's data) is history, not news
NEWS_WINDOW = timedelta(hours=1)


class Hostnames:
    """Reverse DNS with a cache, so a slow or unreachable DNS server cannot stall the collector"""

    def __init__(self, found_seconds=3600, missing_seconds=900):
        self.cache = {}
        self.found_seconds = found_seconds
        self.missing_seconds = missing_seconds

    @staticmethod
    def resolve(ip):
        try:
            return real_hostname(socket.gethostbyaddr(ip)[0], ip)
        except OSError:
            return None

    def lookup(self, ips):
        now = time.monotonic()
        missing = [ip for ip in set(ips) if self.cache.get(ip, (None, 0))[1] <= now]
        if missing:
            with ThreadPoolExecutor(max_workers=8) as pool:
                for ip, name in zip(missing, pool.map(self.resolve, missing)):
                    self.cache[ip] = (name, now + (self.found_seconds if name else self.missing_seconds))
        return {ip: self.cache[ip][0] for ip in ips}


def store(sightings, hostnames, db_path=None):
    """Update devices and addresses; record and announce what is new"""
    if not sightings:
        return
    now = utcnow()
    with database(db_path) as conn:
        learning_until = conn.execute("SELECT value FROM meta WHERE key = 'learning_until'").fetchone()
        learning = bool(learning_until) and now < from_db(learning_until["value"])

        def add_event(kind, s, description, old_mac=None):
            conn.execute(
                "INSERT INTO arp_events (event_type, ip_address, mac_address, hostname, interface,"
                " old_mac_address, timestamp, description) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (kind, s.ip, s.mac, hostnames.get(s.ip), s.interface, old_mac, s.seen_at, description),
            )
            logger.info(f"{kind}: {s.ip} {s.mac} ({s.interface})")

        new_macs = set()
        by_ip = {}
        for s in sorted(sightings, key=lambda s: s.seen_at):
            by_ip.setdefault(s.ip, {})[s.mac] = s  # the latest sighting of each MAC address
            device = conn.execute("SELECT * FROM devices WHERE mac_address = ?", (s.mac,)).fetchone()
            hostname = hostnames.get(s.ip)
            if device is None:
                conn.execute(
                    "INSERT INTO devices (mac_address, hostname, ip_address, interface, first_seen, last_seen)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (s.mac, hostname, s.ip, s.interface, s.seen_at, s.seen_at),
                )
                new_macs.add(s.mac)
                add_event("NEW_DEVICE", s, "New device discovered")
                if not learning and now - from_db(s.seen_at) < NEWS_WINDOW:
                    alerts.new_device(conn, s, hostname, vendor(s.mac), is_private_mac(s.mac))
            elif s.seen_at >= device["last_seen"]:
                conn.execute(
                    "UPDATE devices SET hostname = COALESCE(?, hostname), ip_address = ?, interface = ?,"
                    " last_seen = ? WHERE mac_address = ?",
                    (hostname, s.ip, s.interface, s.seen_at, s.mac),
                )

        for ip, seen in by_ip.items():
            latest = list(seen.values())[-1]
            entry = conn.execute("SELECT * FROM arp_entries WHERE ip_address = ?", (ip,)).fetchone()
            if entry is None:
                conn.execute(
                    "INSERT INTO arp_entries (ip_address, mac_address, hostname, interface, first_seen, last_seen)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (ip, latest.mac, hostnames.get(ip), latest.interface, latest.seen_at, latest.seen_at),
                )
                if latest.mac not in new_macs:
                    add_event("NEW_ENTRY", latest, "Known device on a new address")
                continue
            current = seen.get(entry["mac_address"])
            if current and from_db(latest.seen_at) - from_db(current.seen_at) < CONFLICT_WINDOW:
                latest = current
            if latest.mac != entry["mac_address"]:
                if latest.seen_at <= entry["last_seen"]:
                    continue  # an earlier user of this address
                old = entry["mac_address"]
                add_event("MAC_CHANGE", latest, f"MAC address changed from {old} to {latest.mac}", old)
                alerts.mac_change(conn, latest, old, hostnames.get(ip))
            conn.execute(
                "UPDATE arp_entries SET mac_address = ?, hostname = COALESCE(?, hostname), interface = ?,"
                " last_seen = MAX(last_seen, ?), seen_count = seen_count + 1, is_new = 0 WHERE id = ?",
                (latest.mac, hostnames.get(ip), latest.interface, latest.seen_at, entry["id"]),
            )


class Collector:
    def __init__(self):
        self.names = os.getenv("INTERFACES", "").split()
        self.scan_interval = int(os.getenv("SCAN_INTERVAL_SECONDS") or 300)  # 0 = no active scan
        self.next_scan = 0
        self.file_times = {}
        self.hostnames = Hostnames()

    def get_interfaces(self):
        interfaces = []
        for name in self.names:
            try:
                interface = netscan.get_interface(name)
            except (OSError, ValueError) as e:
                logger.error(f"{name}: {e}")
                continue
            if interface:
                interfaces.append(interface)
        return interfaces

    def read_arpwatch(self, interfaces):
        """arpwatch rewrites its files every 15 minutes"""
        sightings = []
        for name in self.names:
            path = f"{DATA_DIR}/arp-{name}.dat"
            try:
                changed = os.stat(path).st_mtime
                if self.file_times.get(name) != changed:
                    with open(path, errors="replace") as file:
                        sightings += netscan.parse_arpwatch(file.read(), name, interfaces)
                    self.file_times[name] = changed
            except OSError as e:
                logger.error(f"Cannot read {path}: {e}")
        return sightings

    def scan(self, interfaces):
        with database() as conn:
            known = [row["ip_address"] for row in conn.execute(
                "SELECT ip_address FROM arp_entries WHERE last_seen > datetime('now', '-30 days')")]
        sightings = []
        for interface in interfaces:
            try:
                found = netscan.scan(interface, known)
                logger.info(f"Scan of {interface.network} on {interface.name}: {len(found)} addresses in use")
                sightings += found
            except OSError as e:
                logger.error(f"Scan on {interface.name} failed: {e}")
        return sightings

    def collect(self):
        interfaces = self.get_interfaces()
        now = to_db(utcnow())
        sightings = [netscan.Sighting(i.ip, i.mac, i.name, now) for i in interfaces]  # this server
        sightings += netscan.read_neighbours(interfaces)
        sightings += self.read_arpwatch(interfaces)
        if self.scan_interval > 0 and time.monotonic() >= self.next_scan:
            self.next_scan = time.monotonic() + self.scan_interval
            sightings += self.scan(interfaces)
        store(sightings, self.hostnames.lookup([s.ip for s in sightings]))

    def run(self):
        logger.info(f"Collector started for {' '.join(self.names) or 'no interfaces'}")
        while True:
            try:
                self.collect()
            except Exception:
                logger.exception("Collecting failed")
                self.file_times.clear()  # read the files again, their data was not stored
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - collector - %(levelname)s - %(message)s")
    init_db()
    Collector().run()
