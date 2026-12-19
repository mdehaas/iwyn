"""Run inside the container image: python3 -m unittest discover -s tests"""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from ipaddress import ip_network

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common

folder = tempfile.mkdtemp()
common.DB_PATH = os.path.join(folder, "test.db")
import alerts
import arp_collector
import dashboard
import netscan
import outage_monitor
from common import to_db, utcnow
from netscan import Interface, Sighting

dashboard.DB_PATH = common.DB_PATH
A, B, C = "00:11:32:00:00:0a", "00:11:32:00:00:0b", "02:00:00:00:00:0c"
LAN = Interface("lan", "10.0.0.1", ip_network("10.0.0.0/24"), "00:11:32:00:00:01")
VLAN = Interface("vlan", "10.0.1.1", ip_network("10.0.1.0/24"), "00:11:32:00:00:01")


def ago(**delta):
    return to_db(utcnow() - timedelta(**delta))


def rows(sql, *params):
    with common.database() as conn:
        return [tuple(r) for r in conn.execute(sql, params)]


class Receiver(BaseHTTPRequestHandler):
    status, received = 200, []

    def do_POST(self):
        Receiver.received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(Receiver.status)
        self.send_header("Location", "/elsewhere")
        self.end_headers()

    def log_message(self, *args):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        if os.path.exists(common.DB_PATH):
            os.remove(common.DB_PATH)
        self.server = HTTPServer(("127.0.0.1", 0), Receiver)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/secret-token"
        os.environ["WEBHOOK_URL"] = self.url
        os.environ.pop("WEBHOOK_EVENTS", None)
        Receiver.status, Receiver.received = 200, []
        common.init_db()
        self.learned()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def learned(self):
        with common.database() as conn:
            conn.execute("UPDATE meta SET value = ? WHERE key = 'learning_until'", (ago(minutes=1),))

    def store(self, *sightings, names=None):
        arp_collector.store([Sighting(ip, mac, "lan", seen) for ip, mac, seen in sightings], names or {})

    def events(self):
        return rows("SELECT event_type, ip_address, mac_address FROM arp_events ORDER BY id")


class Devices(Base):
    def test_new_device_then_new_address(self):
        self.store(("10.0.0.5", A, ago()), names={"10.0.0.5": "tv"})
        self.store(("10.0.0.5", A, ago()), names={"10.0.0.5": None})
        self.store(("10.0.0.6", A, ago()))
        self.assertEqual(self.events(), [("NEW_DEVICE", "10.0.0.5", A), ("NEW_ENTRY", "10.0.0.6", A)])
        self.assertEqual(rows("SELECT hostname, ip_address FROM devices"), [("tv", "10.0.0.6")])
        self.assertEqual(rows("SELECT event FROM alerts"), [("new_device",)])

    def test_mac_change(self):
        self.store(("10.0.0.5", A, ago(minutes=5)))
        self.store(("10.0.0.5", B, ago()))
        self.assertEqual(self.events()[1:], [("NEW_DEVICE", "10.0.0.5", B), ("MAC_CHANGE", "10.0.0.5", B)])
        self.assertEqual(rows("SELECT COUNT(*) FROM alerts WHERE event = 'mac_change'"), [(0,)])  # off by default

    def test_mac_change_alert_when_enabled(self):
        os.environ["WEBHOOK_EVENTS"] = "mac_change"
        self.store(("10.0.0.5", A, ago(minutes=5)))
        self.store(("10.0.0.5", B, ago()))
        self.assertEqual(rows("SELECT event FROM alerts"), [("mac_change",)])

    def test_conflict_does_not_flip(self):
        self.store(("10.0.0.5", A, ago(minutes=20)))
        for _ in range(4):
            self.store(("10.0.0.5", A, ago()), ("10.0.0.5", B, ago()))
        self.assertEqual([e[0] for e in self.events()], ["NEW_DEVICE", "NEW_DEVICE"])

    def test_old_history_changes_nothing(self):
        self.store(("10.0.0.5", A, ago(minutes=1)))
        self.store(("10.0.0.5", B, ago(days=30)))
        self.assertEqual(rows("SELECT mac_address FROM arp_entries"), [(A,)])
        self.assertEqual(rows("SELECT COUNT(*) FROM alerts"), [(1,)])
        self.assertEqual(rows("SELECT last_seen < datetime('now', '-29 days') FROM devices WHERE mac_address = ?", B), [(1,)])

    def test_no_alerts_while_learning(self):
        with common.database() as conn:
            conn.execute("UPDATE meta SET value = datetime('now', '+1 hour')")
        self.store(("10.0.0.5", A, ago()))
        self.assertEqual(rows("SELECT COUNT(*) FROM alerts"), [(0,)])

    def test_upgrade_keeps_history(self):
        os.remove(common.DB_PATH)
        old = sqlite3.connect(common.DB_PATH)
        for statement in common.SCHEMA.split(";")[:2]:
            old.execute(statement)
        old.execute("INSERT INTO arp_entries (ip_address, mac_address, hostname, interface, first_seen, last_seen)"
                    " VALUES ('10.0.0.5', ?, '10.0.0.5', 'lan', '2026-03-01 00:00:00', '2026-05-01 00:00:00')", (B,))
        old.execute("INSERT INTO arp_events (event_type, ip_address, mac_address, old_mac_address, timestamp)"
                    " VALUES ('MAC_CHANGE', '10.0.0.5', ?, ?, '2026-04-01 00:00:00')", (B, A))
        old.commit()
        old.close()
        common.init_db()
        common.init_db()
        self.assertEqual(rows("SELECT mac_address, hostname, first_seen, last_seen FROM devices ORDER BY 1"), [
            (A, None, "2026-04-01 00:00:00", "2026-04-01 00:00:00"),
            (B, None, "2026-03-01 00:00:00", "2026-05-01 00:00:00")])


class Sources(unittest.TestCase):
    def test_mac(self):
        self.assertEqual(common.normalize_mac("0:11:32:A:b:c"), "00:11:32:0a:0b:0c")
        for bad in ("<incomplete>", "ff:ff:ff:ff:ff:ff", "01:00:5e:00:00:01", "00:00:00:00:00:00", "", None):
            self.assertIsNone(common.normalize_mac(bad))
        self.assertTrue(common.is_private_mac(C))

    @unittest.skipUnless(os.path.exists(common.OUI_FILES[0]), "no manufacturer list")
    def test_vendor_with_parallel_requests(self):
        common._vendors = None
        with ThreadPoolExecutor(8) as pool:
            names = list(pool.map(common.vendor, ["68:d7:9a:00:00:01"] * 8))
        self.assertEqual(names, ["Ubiquiti Inc"] * 8)
        self.assertIsNone(common.vendor(C))

    def test_neighbours(self):
        text = ("10.0.0.5 dev lan lladdr 00:11:32:00:00:0a ref 1 used 0/0/0 probes 1 REACHABLE\n"
                "10.0.0.6 dev lan lladdr 00:11:32:00:00:0b used 0/0/0 probes 4 STALE\n"
                "10.0.0.7 dev lan  used 0/0/0 probes 6 FAILED\n"
                "172.17.0.2 dev docker0 lladdr 02:00:00:00:00:0c REACHABLE\n")
        self.assertEqual([s.ip for s in netscan.parse_neighbours(text, [LAN], "x")], ["10.0.0.5"])

    def test_arpwatch(self):
        text = ("0:11:32:0:0:a\t10.0.0.5\t1772371813\ttv\n0:11:32:0:0:b\t10.0.1.5\t1772371813\n"
                "0:11:32:0:0:b\t169.254.1.1\t1772371813\nbroken\n0:11:32:0:0:b\t10.0.0.6\t99999999999\n")
        self.assertEqual(netscan.parse_arpwatch(text, "lan", [LAN, VLAN]),
                         [Sighting("10.0.0.5", A, "lan", "2026-03-01 13:30:13")])

    def test_arp_packet(self):
        self.assertEqual(netscan.parse_arp(netscan.arp_request(LAN, "10.0.0.9")), ("10.0.0.1", LAN.mac))
        self.assertIsNone(netscan.parse_arp(b"\0" * 60))


class Alerts(Base):
    def test_delivery_and_retry(self):
        self.store(("10.0.0.5", C, ago()))
        Receiver.status = 500
        alerts.deliver_pending()
        self.assertEqual(rows("SELECT status, attempts, last_error FROM alerts"), [("pending", 1, "HTTP 500")])
        alerts.deliver_pending()
        self.assertEqual(len(Receiver.received), 1)  # waits before the next attempt
        Receiver.status = 200
        with common.database() as conn:
            conn.execute("UPDATE alerts SET next_attempt = datetime('now')")
        alerts.deliver_pending()
        self.assertEqual(rows("SELECT status FROM alerts"), [("sent",)])
        payload = Receiver.received[-1]
        self.assertEqual((payload["event"], payload["data"]["mac_address"], payload["data"]["private_mac"]),
                         ("new_device", C, True))
        self.assertTrue(payload["message"] == payload["text"] == payload["content"])

    def test_errors_never_show_the_url(self):
        Receiver.status = 302
        self.assertEqual(alerts.send("{}"), "HTTP 302")
        for url in ("http://127.0.0.1:1/secret", "file:///etc/passwd", "secret", "http://secret host/"):
            os.environ["WEBHOOK_URL"] = url
            self.assertNotIn("secret host", alerts.send("{}"))
            self.assertNotIn("/secret", alerts.send("{}"))

    def test_gives_up(self):
        self.store(("10.0.0.5", A, ago()))
        with common.database() as conn:
            conn.execute("UPDATE alerts SET created_at = ?", (ago(days=4),))
        Receiver.status = 500
        alerts.deliver_pending()
        self.assertEqual(rows("SELECT status FROM alerts"), [("failed",)])

    def test_off_without_url(self):
        os.environ["WEBHOOK_URL"] = ""
        self.store(("10.0.0.5", A, ago()))
        self.assertEqual(rows("SELECT COUNT(*) FROM alerts"), [(0,)])


class Outages(Base):
    def run_checks(self, *checks, start=None):
        self.monitor = getattr(self, "monitor", None) or outage_monitor.OutageMonitor()
        now = start or utcnow() - timedelta(minutes=30)
        for is_online in checks:
            self.wait = self.monitor.update(is_online, now)
            now += timedelta(seconds=self.wait)
        return now

    def test_short_glitch_is_no_outage(self):
        self.run_checks(True, False, False, True)
        self.assertEqual(rows("SELECT COUNT(*) FROM outages"), [(0,)])

    def test_remote_webhook_gets_one_alert_afterwards(self):
        os.environ["WEBHOOK_URL"] = "http://127.0.0.1:1/"
        start = utcnow() - timedelta(minutes=30)
        now = self.run_checks(False, False, False, False, start=start)
        alerts.deliver_pending()
        self.assertEqual(rows("SELECT event, status FROM alerts"), [("outage_started", "pending")])
        os.environ["WEBHOOK_URL"] = self.url
        self.run_checks(True, start=now)
        alerts.deliver_pending()
        self.assertEqual([p["event"] for p in Receiver.received], ["outage_ended"])
        self.assertEqual(Receiver.received[0]["data"]["duration_seconds"], 40)
        self.assertEqual(rows("SELECT started_at, ended_at FROM outages"), [(to_db(start), to_db(now))])

    def test_local_webhook_gets_both(self):
        now = self.run_checks(False, False, False)
        alerts.deliver_pending()
        self.run_checks(True, start=now)
        alerts.deliver_pending()
        self.assertEqual([p["event"] for p in Receiver.received], ["outage_started", "outage_ended"])

    def test_restart_after_long_stop(self):
        start = utcnow() - timedelta(days=2)
        self.run_checks(False, False, False, False, start=start)
        self.monitor = outage_monitor.OutageMonitor()
        self.run_checks(True, start=utcnow())
        self.assertEqual(rows("SELECT ended_at FROM outages"), [(to_db(start + timedelta(seconds=30)),)])


class Api(Base):
    def setUp(self):
        super().setUp()
        self.client = dashboard.app.test_client()

    def test_names(self):
        self.store(("10.0.0.5", A, ago()), ("10.0.0.6", A, ago()))
        url = f"/api/devices/{A}/name"
        self.assertEqual(self.client.put(url, json={"name": " TV "}).json, {"name": "TV"})
        self.store(("10.0.0.5", A, ago()), names={"10.0.0.5": "dns"})
        device = self.client.get("/api/devices").json["devices"][0]
        self.assertEqual((device["name"], device["hostname"], device["online"]), ("TV", "dns", 1))
        self.assertEqual(len(device["other_addresses"]), 1)
        self.assertEqual(self.client.get("/api/arp-events?q=tv").json["total"], 1)
        self.assertEqual(self.client.put(url, json={"name": ""}).json, {"name": None})
        for bad in ({"name": "x" * 65}, {"name": 5}, {}, [], None):
            self.assertEqual(self.client.put(url, json=bad).status_code, 400)
        self.assertEqual(self.client.put(url, data='{"name":"x"}', content_type="text/plain").status_code, 400)
        self.assertEqual(self.client.put(f"/api/devices/{B}/name", json={"name": "x"}).status_code, 404)

    def test_footer(self):
        page = self.client.get("/").text
        self.assertIn(f"IWYN v{common.VERSION} ", page)
        self.assertIn("https://www.gnu.org/licenses/gpl-3.0.html", page)

    def test_status_and_outages(self):
        self.assertNotIn("secret", self.client.get("/api/status").text)
        with common.database() as conn:
            conn.execute("INSERT INTO outages (started_at, last_failed_at) VALUES (?, ?)", (ago(minutes=2), ago()))
        outage = self.client.get("/api/outages").json[0]
        self.assertIsNone(outage["ended_at"])
        self.assertAlmostEqual(outage["duration_seconds"], 120, delta=3)


if __name__ == "__main__":
    unittest.main()
