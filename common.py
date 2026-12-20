#!/usr/bin/env python3
"""Shared database access and helpers"""

import logging
import math
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

# Shown in the dashboard; the git tag and the image tag are the same
VERSION = "0.0.14"

DB_PATH = os.getenv("DB_PATH", "/var/lib/arpwatch/arp.db")
OUI_FILES = ("/usr/share/hwdata/oui.txt", "/usr/share/ieee-data/oui.txt")
# No "new device" alerts in this period after the first start: the first scans
# find devices that were there all along
LEARNING_PERIOD = timedelta(hours=1)

SCHEMA = """
CREATE TABLE IF NOT EXISTS arp_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip_address TEXT NOT NULL,
    mac_address TEXT NOT NULL,
    hostname TEXT,
    interface TEXT,
    is_new BOOLEAN DEFAULT 1,
    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    seen_count INTEGER DEFAULT 1,
    UNIQUE(ip_address, mac_address)
);
CREATE TABLE IF NOT EXISTS arp_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    ip_address TEXT NOT NULL,
    mac_address TEXT NOT NULL,
    hostname TEXT,
    interface TEXT,
    old_mac_address TEXT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    description TEXT
);
CREATE TABLE IF NOT EXISTS devices (
    mac_address TEXT PRIMARY KEY,
    name TEXT,
    hostname TEXT,
    ip_address TEXT,
    interface TEXT,
    first_seen TIMESTAMP NOT NULL,
    last_seen TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS outages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TIMESTAMP NOT NULL,
    last_failed_at TIMESTAMP NOT NULL,
    ended_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ping_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TIMESTAMP NOT NULL,
    ping_ms REAL
);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL,
    next_attempt TIMESTAMP NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    last_error TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_arp_entries_ip ON arp_entries(ip_address);
CREATE INDEX IF NOT EXISTS idx_arp_entries_mac ON arp_entries(mac_address);
CREATE INDEX IF NOT EXISTS idx_arp_events_timestamp ON arp_events(timestamp);
CREATE INDEX IF NOT EXISTS idx_ping_timestamp ON ping_results(timestamp);
CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status, next_attempt);
"""


def interval(name, default):
    """Positive number from an environment variable; 0 means off, empty or invalid means the default"""
    text = (os.getenv(name) or "").strip()
    if not text:
        return default
    try:
        value = float(text)
        if math.isfinite(value) and 0 <= value <= 1_000_000:
            return value
    except ValueError:
        pass
    logging.getLogger(__name__).warning(f"{name} is not a valid number, using {default}")
    return default


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def to_db(moment):
    """Same format as SQLite's CURRENT_TIMESTAMP (UTC)"""
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def from_db(text):
    return datetime.fromisoformat(text)


def local_time(moment):
    """UTC from the database as local time, for messages"""
    return moment.replace(tzinfo=timezone.utc).astimezone().strftime("%d %b %H:%M")


@contextmanager
def database(path=None):
    """One write transaction: commits on success, rolls back on an exception, always closes"""
    conn = sqlite3.connect(path or DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db(path=None):
    """Create missing tables; safe to call from every process"""
    with database(path) as conn:
        for statement in SCHEMA.split(";"):
            if statement.strip():
                conn.execute(statement)
        if conn.execute("SELECT 1 FROM meta WHERE key = 'learning_until'").fetchone():
            return
        # First start of this version: every MAC address in the history is a known device
        history = conn.execute(
            """
            SELECT mac_address AS mac, ip_address, hostname, interface, first_seen, last_seen FROM arp_entries
            UNION ALL
            SELECT mac_address, ip_address, hostname, interface, timestamp, timestamp FROM arp_events
            UNION ALL
            SELECT old_mac_address, ip_address, NULL, interface, timestamp, timestamp
            FROM arp_events WHERE old_mac_address IS NOT NULL
            """
        ).fetchall()
        devices = {}
        for row in history:
            mac = normalize_mac(row["mac"])
            if not mac:
                continue
            known = devices.get(mac)
            first = min(known["first"], row["first_seen"]) if known else row["first_seen"]
            if not known or row["last_seen"] > known["last"]:
                devices[mac] = {"row": row, "first": first, "last": row["last_seen"]}
            else:
                known["first"] = first
        for mac, info in devices.items():
            row = info["row"]
            conn.execute(
                "INSERT OR IGNORE INTO devices (mac_address, hostname, ip_address, interface, first_seen, last_seen)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (mac, real_hostname(row["hostname"], row["ip_address"]), row["ip_address"],
                 row["interface"], info["first"], info["last"]),
            )
        conn.execute(
            "INSERT INTO meta (key, value) VALUES ('learning_until', ?)",
            (to_db(utcnow() + LEARNING_PERIOD),),
        )


def normalize_mac(value):
    """'0:11:32:a:b:c' -> '00:11:32:0a:0b:0c'; None if it is not the address of one device"""
    parts = (value or "").lower().split(":")
    if len(parts) != 6 or not all(re.fullmatch(r"[0-9a-f]{1,2}", part) for part in parts):
        return None
    mac = ":".join(part.zfill(2) for part in parts)
    if mac == "00:00:00:00:00:00" or int(mac[:2], 16) & 1:  # empty or multicast/broadcast
        return None
    return mac


def real_hostname(hostname, ip_address):
    """Resolvers may return the address itself when there is no name"""
    return hostname if hostname and hostname != ip_address else None


def is_private_mac(mac):
    """Locally administered: random (phones, laptops) or virtual, so it has no manufacturer"""
    return bool(int(mac[:2], 16) & 2)


_vendors = None


def vendor(mac):
    """Manufacturer from the IEEE list, or None"""
    global _vendors
    if _vendors is None:
        vendors = {}  # assigned when complete: the dashboard handles requests in parallel
        for path in OUI_FILES:
            if os.path.exists(path):
                with open(path, encoding="utf-8", errors="replace") as file:
                    for line in file:
                        match = re.match(r"([0-9A-F]{2})-([0-9A-F]{2})-([0-9A-F]{2})\s+\(hex\)\s+(.+)", line)
                        if match:
                            vendors["".join(match.group(1, 2, 3)).lower()] = match.group(4).strip()
                break
        _vendors = vendors
    return None if is_private_mac(mac) else _vendors.get(mac[:8].replace(":", ""))
