#!/usr/bin/env python3
"""
Outage Monitor
Checks every minute whether the internet is reachable and records outages
"""

import logging
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import alerts
from common import database, from_db, init_db, to_db, utcnow

logger = logging.getLogger(__name__)

# Addresses, not names: a DNS problem is not an internet outage
DEFAULT_TARGETS = "1.1.1.1:443 8.8.8.8:443 9.9.9.9:443"
CHECK_SECONDS = 60
RECHECK_SECONDS = 10      # after a failure and during an outage
FAILURES_FOR_OUTAGE = 3
TIMEOUT_SECONDS = 4
# Without checks for longer than this (container stopped), the end of an outage is unknown
MAX_GAP = timedelta(minutes=5)


def reachable(target):
    host, _, port = target.rpartition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=TIMEOUT_SECONDS):
            return True
    except OSError:
        return False


def online(targets):
    """One answer is enough: a single service being down is not an outage"""
    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        return any(pool.map(reachable, targets))


class OutageMonitor:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.failures = 0
        self.first_failure = None

    def update(self, is_online, now):
        """Process one check; returns the seconds to wait for the next one"""
        with database(self.db_path) as conn:
            outage = conn.execute("SELECT * FROM outages WHERE ended_at IS NULL").fetchone()
            if is_online:
                self.failures, self.first_failure = 0, None
                if outage:
                    started, last_failed = from_db(outage["started_at"]), from_db(outage["last_failed_at"])
                    ended = now if now - last_failed <= MAX_GAP else last_failed
                    conn.execute("UPDATE outages SET ended_at = ? WHERE id = ?", (to_db(ended), outage["id"]))
                    alerts.outage_ended(conn, outage["id"], started, ended)
                    logger.info("Internet is back")
                return CHECK_SECONDS
            if outage:
                conn.execute("UPDATE outages SET last_failed_at = ? WHERE id = ?", (to_db(now), outage["id"]))
                return RECHECK_SECONDS
            self.failures += 1
            self.first_failure = self.first_failure or now
            if self.failures >= FAILURES_FOR_OUTAGE:
                cursor = conn.execute("INSERT INTO outages (started_at, last_failed_at) VALUES (?, ?)",
                                      (to_db(self.first_failure), to_db(now)))
                alerts.outage_started(conn, cursor.lastrowid, self.first_failure)
                logger.warning("Internet is down")
            return RECHECK_SECONDS


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - outages - %(levelname)s - %(message)s")
    targets = (os.getenv("OUTAGE_TARGETS") or DEFAULT_TARGETS).split()
    init_db()
    monitor = OutageMonitor()
    logger.info(f"Checking {' '.join(targets)} every {CHECK_SECONDS} seconds")
    while True:
        wait = RECHECK_SECONDS
        try:
            started = utcnow()  # an outage starts when the check starts, not when it times out
            wait = monitor.update(online(targets), started)
        except Exception:
            logger.exception("Outage check failed")
        time.sleep(wait)


if __name__ == "__main__":
    main()
