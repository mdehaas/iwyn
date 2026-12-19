#!/usr/bin/env python3
"""
Alerts by webhook
Alerts are queued in the database and retried, so they survive an outage and a restart.
Send a test alert: python3 /app/alerts.py test
"""

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import timedelta

from common import database, from_db, init_db, local_time, to_db, utcnow

logger = logging.getLogger(__name__)

EVENTS = ("new_device", "mac_change", "outage_started", "outage_ended", "isp_changed")
DEFAULT_EVENTS = "new_device outage_started outage_ended isp_changed"
GIVE_UP_AFTER = timedelta(days=3)


def webhook_url():
    return os.getenv("WEBHOOK_URL", "").strip()


def enabled_events():
    return set((os.getenv("WEBHOOK_EVENTS") or DEFAULT_EVENTS).replace(",", " ").split())


def build(event, title, message, data):
    # "text" is what Slack-like services show, "content" is what Discord shows
    return {"event": event, "title": title, "message": message, "text": message, "content": message,
            "timestamp": to_db(utcnow()).replace(" ", "T") + "Z", "data": data}


def queue(conn, event, title, message, data):
    if not webhook_url() or event not in enabled_events():
        return
    now = to_db(utcnow())
    conn.execute(
        "INSERT INTO alerts (event, payload, created_at, next_attempt) VALUES (?, ?, ?, ?)",
        (event, json.dumps(build(event, title, message, data)), now, now),
    )


def new_device(conn, sighting, hostname, vendor, private):
    maker = vendor or ("private MAC address" if private else "unknown manufacturer")
    queue(conn, "new_device", "New device on the network",
          f"New device: {hostname or 'unknown name'} ({maker}), {sighting.ip} on {sighting.interface}, {sighting.mac}",
          {"ip_address": sighting.ip, "mac_address": sighting.mac, "hostname": hostname,
           "manufacturer": vendor, "private_mac": private, "interface": sighting.interface})


def mac_change(conn, sighting, old_mac, hostname):
    queue(conn, "mac_change", "MAC address changed",
          f"{sighting.ip} ({hostname or 'unknown name'}) changed from {old_mac} to {sighting.mac}",
          {"ip_address": sighting.ip, "mac_address": sighting.mac, "old_mac_address": old_mac,
           "hostname": hostname, "interface": sighting.interface})


def duration_text(seconds):
    if seconds < 60:
        return f"{seconds} seconds"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    return f"{minutes // 60} h {minutes % 60} min"


def outage_started(conn, outage_id, started):
    # Only arrives during the outage if the webhook is on the local network
    queue(conn, "outage_started", "Internet outage", f"The internet connection is down since {local_time(started)}",
          {"outage_id": outage_id, "started_at": to_db(started).replace(" ", "T") + "Z"})


def outage_ended(conn, outage_id, started, ended):
    # A start alert that could not be delivered is old news now
    conn.execute("DELETE FROM alerts WHERE status = 'pending' AND event = 'outage_started'")
    seconds = int((ended - started).total_seconds())
    queue(conn, "outage_ended", "Internet is back",
          f"The internet connection is back. It was down for {duration_text(seconds)}, "
          f"from {local_time(started)} to {local_time(ended)}",
          {"outage_id": outage_id, "started_at": to_db(started).replace(" ", "T") + "Z",
           "ended_at": to_db(ended).replace(" ", "T") + "Z", "duration_seconds": seconds})
    # Everything that waited for the connection can go now
    conn.execute("UPDATE alerts SET next_attempt = ? WHERE status = 'pending'", (to_db(utcnow()),))


def isp_changed(conn, old, new):
    queue(conn, "isp_changed", "Other internet provider",
          f"The internet connection now uses {new['name']} (AS{new['asn']}) instead of {old['name']} (AS{old['asn']})",
          {"isp": new["name"], "asn": new["asn"], "old_isp": old["name"], "old_asn": old["asn"]})


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Following a redirect would turn the POST into a GET without the alert"""

    def redirect_request(self, *args):
        return None


def send(payload):
    """None if delivered, otherwise a short error that never contains the URL: that is often a secret"""
    try:
        request = urllib.request.Request(
            webhook_url(), data=payload.encode(), method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "IWYN"})
        if request.type not in ("http", "https"):
            return "WEBHOOK_URL must start with http:// or https://"
        with urllib.request.build_opener(NoRedirect).open(request, timeout=10):
            return None
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except urllib.error.URLError as e:
        return f"No connection ({type(e.reason).__name__})"
    except Exception as e:
        return type(e).__name__


def deliver_pending():
    """Send everything that is due"""
    now = utcnow()
    with database() as conn:
        due = conn.execute(
            "SELECT * FROM alerts WHERE status = 'pending' AND next_attempt <= ? ORDER BY id LIMIT 20",
            (to_db(now),)).fetchall()
        conn.execute("DELETE FROM alerts WHERE status != 'pending' AND created_at < ?",
                     (to_db(now - timedelta(days=90)),))
    for alert in due:
        error = send(alert["payload"])  # not inside a transaction: this can take a while
        attempts = alert["attempts"] + 1
        now = utcnow()
        if error is None:
            status = "sent"
            logger.info(f"Alert {alert['id']} ({alert['event']}) sent")
        else:
            status = "failed" if now - from_db(alert["created_at"]) > GIVE_UP_AFTER else "pending"
            logger.warning(f"Alert {alert['id']} ({alert['event']}) not delivered: {error}")
        wait = min(15 * 2 ** (attempts - 1), 900) if attempts < 8 else 900
        with database() as conn:
            conn.execute(
                "UPDATE alerts SET status = ?, attempts = ?, last_error = ?, next_attempt = ? WHERE id = ?",
                (status, attempts, error, to_db(now + timedelta(seconds=wait)), alert["id"]))
        if error and error.startswith("No connection"):
            break  # the others will not get through either


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - alerts - %(levelname)s - %(message)s")
    if sys.argv[1:] == ["test"]:
        if not webhook_url():
            sys.exit("WEBHOOK_URL is not set")
        error = send(json.dumps(build("test", "Test alert", "Test alert from IWYN", {})))
        sys.exit(f"Not delivered: {error}" if error else print("Delivered"))
    init_db()
    unknown = enabled_events() - set(EVENTS)
    if unknown:
        logger.warning(f"Unknown names in WEBHOOK_EVENTS: {' '.join(sorted(unknown))}")
    logger.info("Alerts are on" if webhook_url() else "Alerts are off: WEBHOOK_URL is not set")
    while True:
        try:
            if webhook_url():
                deliver_pending()
        except Exception:
            logger.exception("Delivering alerts failed")
        time.sleep(5)


if __name__ == "__main__":
    main()
