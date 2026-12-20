#!/usr/bin/env python3
"""
Speedtest Monitor
Periodically runs speedtest and stores results in SQLite database
"""

import subprocess
import re
import sqlite3
import time
import logging
import threading
from datetime import datetime, timedelta, timezone
import json

import isp
import ping
from common import init_db, interval

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

DB_PATH = "/var/lib/arpwatch/arp.db"
RETRY_AFTER_FAILURE = timedelta(minutes=30)

class SpeedtestMonitor:
    def __init__(self, db_path=DB_PATH, interval_hours=6):
        self.db_path = db_path
        self.interval_hours = interval_hours
        self.interval_seconds = interval_hours * 3600
        self.init_database()
        self.isp_checker = isp.Checker()
        self.ping_checker = ping.Checker(db_path)
    
    def init_database(self):
        """Initialize speedtest table in database"""
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS speedtest_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    download_mbps REAL,
                    upload_mbps REAL,
                    ping_ms REAL,
                    server_name TEXT,
                    server_location TEXT,
                    server_country TEXT,
                    isp TEXT,
                    status TEXT DEFAULT 'success',
                    error_message TEXT,
                    data_used_gb REAL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_speedtest_timestamp 
                ON speedtest_results(timestamp DESC)
            """)
            conn.commit()
        logger.info(f"Speedtest database initialized at {self.db_path}")
    
    def run_speedtest(self):
        """Run speedtest-cli and return results"""
        try:
            logger.info("Starting speedtest...")
            
            # Run speedtest-cli with JSON output
            result = subprocess.run(
                ["speedtest", "--simple"],
                capture_output=True,
                timeout=600,  # 10 minute timeout
                text=True
            )
            
            if result.returncode != 0:
                error = result.stderr.strip() or f"speedtest exited with code {result.returncode}"
                logger.error(f"Speedtest failed: {error}")
                return {
                    'status': 'error',
                    'error_message': error
                }
            
            # Parse simple output: lines like:
            # Ping: 15.007 ms
            # Download: 93.36 Mbit/s
            # Upload: 12.45 Mbit/s
            lines = [l.strip() for l in result.stdout.strip().splitlines() if l.strip()]
            ping = download = upload = None
            for line in lines:
                low = line.lower()
                if low.startswith('ping'):
                    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", line)
                    if m:
                        ping = float(m.group(1))
                elif low.startswith('download'):
                    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z/0-9.-]*)", line)
                    if m:
                        val = float(m.group(1))
                        unit = (m.group(2) or '').lower()
                        if 'k' in unit:
                            val = val / 1000.0
                        elif 'g' in unit:
                            val = val * 1000.0
                        # assume megabit if unit missing or contains 'm'
                        download = val
                elif low.startswith('upload'):
                    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*([a-zA-Z/0-9.-]*)", line)
                    if m:
                        val = float(m.group(1))
                        unit = (m.group(2) or '').lower()
                        if 'k' in unit:
                            val = val / 1000.0
                        elif 'g' in unit:
                            val = val * 1000.0
                        upload = val

            if ping is not None and download is not None and upload is not None:
                logger.info(
                    f"Speedtest Results - Download: {download:.2f} Mbps, "
                    f"Upload: {upload:.2f} Mbps, Ping: {ping:.2f} ms"
                )
                return {
                    'download_mbps': download,
                    'upload_mbps': upload,
                    'ping_ms': ping,
                    'status': 'success'
                }
            else:
                logger.error(f"Unexpected speedtest output, raw:\n{result.stdout}")
                return {
                    'status': 'error',
                    'error_message': 'Unexpected speedtest output',
                    'raw_output': result.stdout
                }
                
        except subprocess.TimeoutExpired:
            logger.error("Speedtest timed out after 10 minutes")
            return {
                'status': 'error',
                'error_message': 'Speedtest timed out after 10 minutes'
            }
        except FileNotFoundError:
            logger.error("speedtest-cli not found. Install with: pip install speedtest-cli")
            return {
                'status': 'error',
                'error_message': 'speedtest-cli not installed'
            }
        except Exception as e:
            logger.error(f"Error running speedtest: {e}")
            return {
                'status': 'error',
                'error_message': str(e)
            }
    
    def store_result(self, result):
        """Store speedtest result in database"""
        if not result:
            return False
        
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO speedtest_results 
                    (download_mbps, upload_mbps, ping_ms, isp, status, error_message)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.get('download_mbps'),
                        result.get('upload_mbps'),
                        result.get('ping_ms'),
                        result.get('isp'),
                        result.get('status', 'unknown'),
                        result.get('error_message')
                    )
                )
                conn.commit()
            logger.info("Speedtest result stored in database")
            return True
        except Exception as e:
            logger.error(f"Error storing speedtest result: {e}")
            return False
    
    def should_run_test(self):
        """Check if enough time has passed since last test"""
        if not self.interval_hours:
            return False
        try:
            # SQLite's CURRENT_TIMESTAMP is UTC, so compare with UTC
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            with sqlite3.connect(self.db_path) as conn:
                last_failure = conn.execute(
                    "SELECT MAX(timestamp) FROM speedtest_results WHERE status != 'success'"
                ).fetchone()[0]
                if last_failure and now - datetime.fromisoformat(last_failure) < RETRY_AFTER_FAILURE:
                    return False

                cursor = conn.execute(
                    "SELECT MAX(timestamp) FROM speedtest_results WHERE status = 'success'"
                )
                last_test = cursor.fetchone()[0]
                
                if not last_test:
                    # No successful test yet
                    return True
                
                last_test_time = datetime.fromisoformat(last_test)
                time_since_last = now - last_test_time
                
                if time_since_last >= timedelta(hours=self.interval_hours):
                    logger.info(
                        f"Last successful test was {time_since_last.total_seconds()/3600:.1f} hours ago. "
                        f"Running new test."
                    )
                    return True
                else:
                    logger.info(
                        f"Last test was {time_since_last.total_seconds()/3600:.1f} hours ago. "
                        f"Next test in {(timedelta(hours=self.interval_hours) - time_since_last).total_seconds()/3600:.1f} hours."
                    )
                    return False
        except Exception as e:
            logger.error(f"Error checking last test time: {e}")
            return False
    
    def monitor_loop(self):
        """Main monitoring loop"""
        logger.info(f"Speedtest every {self.interval_hours:g} hours" if self.interval_hours else "Speedtest is off")
        
        # Ping first, and never at the same time as a speedtest: that would raise the result
        self.ping_checker.check()
        # Run test on startup if no results exist
        self.check_and_run_test()
        self.isp_checker.check()
        
        while True:
            try:
                time.sleep(60)  # Check every minute if test is due
                self.ping_checker.check()
                self.check_and_run_test()
                self.isp_checker.check()
            except Exception as e:
                logger.error(f"Error in monitor loop: {e}")
                time.sleep(60)
    
    def check_and_run_test(self):
        """Check if test is due and run if necessary"""
        if self.should_run_test():
            provider = isp.refresh()
            result = self.run_speedtest()
            if result:
                result['isp'] = provider
                self.store_result(result)

def main():
    """Main entry point"""
    interval_hours = interval('SPEEDTEST_INTERVAL_HOURS', 6)
    
    init_db()
    monitor = SpeedtestMonitor(interval_hours=interval_hours)
    
    # Run monitor in main thread
    try:
        monitor.monitor_loop()
    except KeyboardInterrupt:
        logger.info("Speedtest monitor shutdown requested")

if __name__ == "__main__":
    main()
