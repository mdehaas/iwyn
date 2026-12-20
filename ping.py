#!/usr/bin/env python3
"""
Ping
Measures the response time of the internet connection, separately from the speed tests
"""

import logging
import re
import subprocess
from datetime import timedelta

from common import database, from_db, interval, to_db, utcnow

logger = logging.getLogger(__name__)

TARGET = "1.1.1.1"
COUNT = 5
DEFAULT_MINUTES = 15
# The monitor looks once a minute: without this, 15 minutes would often become 16
TOLERANCE = timedelta(seconds=30)


def measure():
    """Average of a few pings in milliseconds, or None without an answer"""
    result = subprocess.run(["ping", "-c", str(COUNT), "-W", "2", TARGET],
                            capture_output=True, text=True, timeout=30)
    times = [float(value) for value in re.findall(r"time=([0-9.]+)", result.stdout)]
    return sum(times) / len(times) if times else None


class Checker:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.minutes = interval("PING_INTERVAL_MINUTES", DEFAULT_MINUTES)
        logger.info(f"Ping every {self.minutes:g} minutes" if self.minutes else "Ping is off")

    def due(self, now):
        if not self.minutes:
            return False
        with database(self.db_path) as conn:
            last = conn.execute("SELECT MAX(timestamp) FROM ping_results").fetchone()[0]
        return not last or now - from_db(last) >= timedelta(minutes=self.minutes) - TOLERANCE

    def check(self):
        """Measure and store when it is time; never raises, the speed tests must go on"""
        try:
            now = utcnow()
            if not self.due(now):
                return
            ping_ms = None
            try:
                ping_ms = measure()
            except (OSError, subprocess.SubprocessError) as error:
                logger.error(f"Ping failed: {error}")
            with database(self.db_path) as conn:
                conn.execute("INSERT INTO ping_results (timestamp, ping_ms) VALUES (?, ?)", (to_db(now), ping_ms))
            logger.info("No answer to ping" if ping_ms is None else f"Ping: {ping_ms:.1f} ms")
        except Exception:
            logger.exception("Ping check failed")
