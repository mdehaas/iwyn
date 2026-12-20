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
from unittest import mock
from ipaddress import ip_network

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import common

folder = tempfile.mkdtemp()
common.DB_PATH = os.path.join(folder, "test.db")
import alerts
import arp_collector
import dashboard
import isp
import netscan
import outage_monitor
import ping
import speedtest_monitor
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


class Provider(Base):
    KPN, ODIDO = (1136, "KPN KPN B.V."), (50266, "Odido Odido Netherlands B.V.")

    def setUp(self):
        super().setUp()
        os.environ.pop("ISP_NAMES", None)
        self.addCleanup(os.environ.pop, "ISP_NAMES", None)

    def refresh(self, result):
        with mock.patch.object(isp, "lookup", side_effect=[result]):
            return isp.refresh()

    def alerts(self):
        return [json.loads(p)["message"] for p, in rows("SELECT payload FROM alerts WHERE event = 'isp_changed'")]

    def test_names(self):
        for asn, holder, name in (
                (1136, "KPN KPN B.V.", "KPN"), (3265, "XS4ALL-NL KPN B.V.", "KPN"),
                (33915, "TNF-AS Vodafone Libertel B.V.", "VodafoneZiggo"), (3320, "DTAG Deutsche Telekom AG", "Deutsche Telekom"),
                (7922, "COMCAST-7922 - Comcast Cable Communications, LLC", "Comcast Cable Communications"),
                (4713, "OCN - NTT DOCOMO BUSINESS,Inc.", "NTT DOCOMO BUSINESS"), (12322, "PROXAD Free SAS", "Free"),
                (8283, "COLOCLUE-AS Netwerkvereniging Coloclue", "Netwerkvereniging Coloclue"),
                (701, "UUNET - Verizon Business", "Verizon Business"), (64500, "ONLYCODE", "ONLYCODE"),
                (64500, "", "AS64500"), (64500, None, "AS64500")):
            self.assertEqual(isp.readable(asn, holder), name)
        os.environ["ISP_NAMES"] = "AS1136 = My provider, x=y, 5=, 33915=Ziggo"
        self.assertEqual(isp.own_names(), {1136: "My provider", 33915: "Ziggo"})
        self.assertEqual(isp.readable(1136, "KPN KPN B.V."), "My provider")

    def test_change_alerts_once(self):
        self.assertEqual(self.refresh(self.KPN), "KPN")
        self.refresh(self.KPN)
        self.refresh((1136, "KPN Newname B.V."))   # renamed after a merger
        self.refresh((3265, "XS4ALL Newname B.V."))  # another network of the same provider
        self.assertEqual(self.alerts(), [])
        self.assertEqual(self.refresh(self.ODIDO), "Odido Netherlands")
        self.refresh(self.ODIDO)
        self.assertEqual(self.alerts(), [
            "The internet connection now uses Odido Netherlands (AS50266) instead of Newname (AS3265)"])

    def test_failure_keeps_the_last_one_and_hides_the_address(self):
        self.assertIsNone(self.refresh(OSError("203.0.113.9")))
        self.refresh(self.KPN)
        with self.assertLogs("isp") as log:
            self.assertEqual(self.refresh(OSError("203.0.113.9")), "KPN")
        self.assertNotIn("203.0.113.9", "".join(log.output))

    def test_lookup(self):
        paths = []

        def get(path, ipv4=False):
            paths.append((path.rpartition("=")[2], ipv4))
            if "whats-my-ip" in path:
                if ipv4:
                    raise OSError("no IPv4")
                return {"ip": "2001:db8::1"}
            return {"asns": ["3265", "1136"]} if "network-info" in path else {"holder": "KPN KPN B.V."}
        with mock.patch.object(isp, "get", get):
            self.assertEqual(isp.lookup(1136), (1136, "KPN KPN B.V."))
            self.assertEqual(isp.lookup()[0], 3265)
        self.assertIn(("2001%3Adb8%3A%3A1", False), paths)
        with mock.patch.object(isp, "get", lambda path, ipv4=False: {"ip": "203.0.113.9", "asns": []}):
            self.assertRaises(ValueError, isp.lookup)

    def test_when_to_check(self):
        now = utcnow()
        self.assertTrue(isp.Checker().due(now))
        self.refresh(self.KPN)
        checker = isp.Checker()
        self.assertFalse(checker.due(now))
        self.assertTrue(checker.due(now + timedelta(hours=25)))
        checker.last_try = now + timedelta(hours=25)
        self.assertFalse(checker.due(now + timedelta(hours=25, minutes=5)))
        self.assertTrue(checker.due(now + timedelta(hours=25, minutes=16)))
        checker.last_try = None
        with common.database() as conn:
            conn.execute("INSERT INTO outages (started_at, last_failed_at) VALUES (?, ?)", (ago(), ago()))
        self.assertFalse(checker.due(now + timedelta(hours=25)))  # no internet: no point in asking
        with common.database() as conn:
            conn.execute("UPDATE outages SET ended_at = ?", (to_db(now + timedelta(minutes=2)),))
        self.assertTrue(checker.due(now + timedelta(minutes=3)))

    def test_speedtest_stores_the_provider(self):
        monitor = speedtest_monitor.SpeedtestMonitor(common.DB_PATH)
        result = {"download_mbps": 100.0, "upload_mbps": 50.0, "ping_ms": 5.0, "status": "success"}
        with mock.patch.object(monitor, "run_speedtest", return_value=result), \
                mock.patch.object(isp, "lookup", return_value=self.KPN):
            monitor.check_and_run_test()
        self.assertEqual(rows("SELECT download_mbps, upload_mbps, ping_ms, isp, status FROM speedtest_results"),
                         [(100.0, 50.0, 5.0, "KPN", "success")])
        client = dashboard.app.test_client()
        self.assertEqual(client.get("/api/speedtest-results").json[0]["isp"], "KPN")
        self.assertEqual(client.get("/api/speedtest-latest").json["isp"], "KPN")
        self.assertEqual(client.get("/api/status").json["isp"], {"name": "KPN", "asn": 1136, "owner": "KPN KPN B.V."})


class Ping(Base):
    OUTPUT = "64 bytes from 1.1.1.1: seq=0 ttl=57 time=14.0 ms\n64 bytes from 1.1.1.1: seq=1 ttl=57 time=16.0 ms\n"

    def setUp(self):
        super().setUp()
        for name in ("PING_INTERVAL_MINUTES", "TEST_INTERVAL"):
            os.environ.pop(name, None)
            self.addCleanup(os.environ.pop, name, None)
        speedtest_monitor.SpeedtestMonitor(common.DB_PATH)  # creates its own table

    def check(self, **result):
        with mock.patch.object(ping.subprocess, "run", **result) as run:
            ping.Checker().check()
        return run.called

    def test_setting(self):
        for text, value in (("", 15), ("30", 30), ("0.5", 0.5), ("0", 0), (" 5 ", 5),
                            ("-1", 15), ("abc", 15), ("nan", 15), ("inf", 15), ("1e300", 15)):
            os.environ["TEST_INTERVAL"] = text
            self.assertEqual(common.interval("TEST_INTERVAL", 15), value)

    def test_store_average_then_wait(self):
        answer = mock.Mock(stdout=self.OUTPUT)
        self.assertTrue(self.check(return_value=answer))
        self.assertFalse(self.check(return_value=answer))
        self.assertEqual(rows("SELECT ping_ms FROM ping_results"), [(15.0,)])
        checker, now = ping.Checker(), utcnow()
        self.assertFalse(checker.due(now + timedelta(minutes=14)))
        self.assertTrue(checker.due(now + timedelta(minutes=15)))
        os.environ["PING_INTERVAL_MINUTES"] = "60"
        self.assertFalse(ping.Checker().due(now + timedelta(minutes=58)))
        self.assertTrue(ping.Checker().due(now + timedelta(minutes=60)))

    def test_no_answer(self):
        self.check(return_value=mock.Mock(stdout=""))
        self.assertEqual(rows("SELECT ping_ms FROM ping_results"), [(None,)])
        with common.database() as conn:
            conn.execute("DELETE FROM ping_results")
        with self.assertLogs("ping", "ERROR"):
            self.check(side_effect=ping.subprocess.TimeoutExpired("ping", 30))
        self.assertEqual(rows("SELECT ping_ms FROM ping_results"), [(None,)])

    def test_off(self):
        os.environ["PING_INTERVAL_MINUTES"] = "0"
        self.assertFalse(self.check())
        self.assertFalse(speedtest_monitor.SpeedtestMonitor(common.DB_PATH, 0).should_run_test())
        self.assertTrue(speedtest_monitor.SpeedtestMonitor(common.DB_PATH, 6).should_run_test())

    def test_api(self):
        hour = utcnow().replace(minute=0, second=0) - timedelta(hours=3)
        with common.database() as conn:
            for minutes, value in ((0, 10.0), (15, 20.0), (30, None), (60, None)):
                conn.execute("INSERT INTO ping_results (timestamp, ping_ms) VALUES (?, ?)",
                             (to_db(hour + timedelta(minutes=minutes)), value))
        client = dashboard.app.test_client()
        self.assertEqual([p["ping_ms"] for p in client.get("/api/ping-results?days=7").json], [10.0, 20.0, None, None])
        self.assertEqual([p["ping_ms"] for p in client.get("/api/ping-results?days=30").json], [15.0, None])

    def test_api_keeps_the_older_pings(self):
        with common.database() as conn:
            for hours, down, value in ((30, 100, 25.0), (24, 0, 26.0), (18, 100, 1800000.0), (12, 100, 27.0), (1, 100, 28.0)):
                conn.execute("INSERT INTO speedtest_results (timestamp, download_mbps, upload_mbps, ping_ms) VALUES (?, ?, 50, ?)",
                             (ago(hours=hours), down, value))
        client = dashboard.app.test_client()
        found = lambda days: [(p["source"], p["ping_ms"]) for p in client.get(f"/api/ping-results?days={days}").json]
        old = [("speedtest", 25.0), ("speedtest", None), ("speedtest", 27.0)]
        self.assertEqual(found(7), old + [("speedtest", 28.0)])
        with common.database() as conn:
            conn.execute("INSERT INTO ping_results (timestamp, ping_ms) VALUES (?, 14.0)", (ago(hours=2),))
        for days in (7, 30):
            self.assertEqual(found(days), old + [("ping", 14.0)])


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
        self.assertIn(f"IWYN {common.VERSION} ", page)
        self.assertIn("https://www.gnu.org/licenses/gpl-3.0.html", page)

    def test_favicon(self):
        with self.client.get("/favicon.ico") as response:
            self.assertEqual((response.status_code, response.mimetype), (200, "image/x-icon"))
            self.assertTrue(response.data.startswith(b"\0\0\1\0"))

    def test_status_and_outages(self):
        self.assertNotIn("secret", self.client.get("/api/status").text)
        with common.database() as conn:
            conn.execute("INSERT INTO outages (started_at, last_failed_at) VALUES (?, ?)", (ago(minutes=2), ago()))
        outage = self.client.get("/api/outages").json[0]
        self.assertIsNone(outage["ended_at"])
        self.assertAlmostEqual(outage["duration_seconds"], 120, delta=3)


if __name__ == "__main__":
    unittest.main()
