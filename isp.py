#!/usr/bin/env python3
"""
Internet provider
Finds the network (AS number) this connection belongs to and its registered owner, with RIPEstat.
The public IP address is needed for that, but never stored or logged.
Show the current provider: python3 /app/isp.py
"""

import http.client
import json
import logging
import os
import re
from datetime import timedelta
from urllib.parse import quote

import alerts
from common import database, from_db, init_db, to_db, utcnow

logger = logging.getLogger(__name__)

HOST = "stat.ripe.net"
TIMEOUT_SECONDS = 30  # RIPEstat is sometimes slow
CHECK_EVERY = timedelta(hours=24)
RETRY_AFTER_FAILURE = timedelta(minutes=15)
# Networks whose registered owner is not the name people know
KNOWN_NAMES = {9143: "VodafoneZiggo", 33915: "VodafoneZiggo"}
LEGAL_FORM = re.compile(
    r"[\s,]+(B\.?V\.?|N\.?V\.?|S\.?A\.?S?\.?|S\.?p\.?A\.?|S\.?R\.?L\.?|A\.?G\.?|GmbH|A/S|AB|AS|Oy|Ltda\.?|"
    r"L\.?L\.?C\.?|Inc\.?|Ltd\.?|Limited|PLC|Corp\.?|Corporation)$", re.IGNORECASE)


def get(path, ipv4=False):
    # Bound to an IPv4 address, the connection cannot use IPv6
    connection = http.client.HTTPSConnection(
        HOST, timeout=TIMEOUT_SECONDS, source_address=("0.0.0.0", 0) if ipv4 else None)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        return json.loads(response.read(1_000_000))["data"]
    finally:
        connection.close()


def public_ip():
    """IPv4 if there is one: IPv6 can go through another network, which would look like a new provider"""
    path = "/data/whats-my-ip/data.json"
    try:
        return get(path, ipv4=True)["ip"]
    except OSError:
        return get(path)["ip"]


def lookup(known_asn=None):
    """(AS number, registered owner) of this connection"""
    networks = [int(asn) for asn in get(f"/data/network-info/data.json?resource={quote(public_ip(), safe='')}")["asns"]]
    if not networks:
        raise ValueError("no network found")
    # An address can be announced by several networks: stay with the one we know
    asn = known_asn if known_asn in networks else networks[0]
    return asn, get(f"/data/as-overview/data.json?resource=AS{asn}")["holder"]


def own_names():
    """ISP_NAMES="1136=My provider, 33915=Ziggo" """
    names = {}
    for item in os.getenv("ISP_NAMES", "").split(","):
        asn, _, name = item.partition("=")
        asn = asn.strip().upper().removeprefix("AS")
        if asn.isdecimal() and name.strip():
            names[int(asn)] = name.strip()
    return names


def readable(asn, holder):
    """'KPN KPN B.V.' or 'COMCAST-7922 - Comcast Cable Communications, LLC' without code and legal form"""
    name = own_names().get(asn) or KNOWN_NAMES.get(asn)
    if name:
        return name
    code, dash, owner = (holder or "").strip().partition(" - ")
    if not dash:
        code, _, owner = code.partition(" ")
    name = owner.strip() or code or f"AS{asn}"
    return LEGAL_FORM.sub("", name) or name


def current(conn):
    """The last known provider, or None"""
    row = conn.execute("SELECT value FROM meta WHERE key = 'isp'").fetchone()
    if not row:
        return None
    isp = json.loads(row[0])
    return {**isp, "name": readable(isp["asn"], isp["holder"])}


def refresh():
    """Look up the provider; returns its name, or the last known one if the lookup fails"""
    with database() as conn:
        before = current(conn)
    try:
        asn, holder = lookup(before and before["asn"])
    except Exception as e:
        # Only the type: the message can contain the public IP address
        logger.warning(f"Provider lookup failed: {type(e).__name__}")
        return before and before["name"]
    name = readable(asn, holder)
    with database() as conn:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('isp', ?)",
                     (json.dumps({"asn": asn, "holder": holder, "checked_at": to_db(utcnow())}),))
        # Another network of the same provider, or a new name for the same network, is not a new provider
        if before and before["asn"] != asn and before["name"] != name:
            alerts.isp_changed(conn, before, {"asn": asn, "name": name})
    if not before or (before["asn"], before["name"]) != (asn, name):
        logger.info(f"Internet provider: {name} (AS{asn})")
    return name


class Checker:
    """Once a day, and after an outage: the connection may have moved to another provider"""

    def __init__(self):
        self.last_try = None

    def due(self, now):
        if self.last_try and now - self.last_try < RETRY_AFTER_FAILURE:
            return False
        with database() as conn:
            isp = current(conn)
            if conn.execute("SELECT 1 FROM outages WHERE ended_at IS NULL").fetchone():
                return False
            if not isp or now - from_db(isp["checked_at"]) >= CHECK_EVERY:
                return True
            return bool(conn.execute("SELECT 1 FROM outages WHERE ended_at >= ?", (isp["checked_at"],)).fetchone())

    def check(self):
        now = utcnow()
        if self.due(now):
            self.last_try = now
            refresh()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - isp - %(levelname)s - %(message)s")
    init_db()
    print(refresh() or "Unknown")
