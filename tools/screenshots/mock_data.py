"""Fictional data for the README screenshots. Runs inside the image."""
import json, math, random, sqlite3, sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, '/app')
import common
common.init_db()
random.seed(7)
now = datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
ts = lambda d: (now - d).strftime('%Y-%m-%d %H:%M:%S')
c = sqlite3.connect(common.DB_PATH)
c.execute("""CREATE TABLE IF NOT EXISTS speedtest_results (id INTEGER PRIMARY KEY AUTOINCREMENT,
 timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP, download_mbps REAL, upload_mbps REAL, ping_ms REAL,
 server_name TEXT, server_location TEXT, server_country TEXT, isp TEXT, status TEXT DEFAULT 'success',
 error_message TEXT, data_used_gb REAL)""")
c.execute("UPDATE meta SET value=? WHERE key='learning_until'", (ts(timedelta(days=60)),))
c.execute("INSERT OR REPLACE INTO meta VALUES('isp',?)", (json.dumps(
    {"asn": 64500, "holder": "EXAMPLENET - Example Networks B.V.", "checked_at": ts(timedelta(hours=3))}),))
# (prefix, name, hostname, ip, first seen days ago, last seen minutes ago)
D = [
 ('d424dd', 'Router', 'fritz.box', 1, 60, 0),
 ('f09fc2', 'Access point upstairs', 'ap-upstairs', 2, 60, 0),
 ('f09fc2', 'Access point living room', 'ap-living', 3, 60, 0),
 ('9009d0', 'NAS', 'nas', 10, 60, 0),
 ('d83add', 'Home Assistant', 'homeassistant', 11, 60, 0),
 ('d83add', None, 'pihole', 12, 45, 0),
 ('f0ee7a', "Anna's MacBook", 'annas-macbook', 20, 60, 2),
 ('e4c767', 'Work laptop', 'lt-4471', 21, 30, 600),
 ('641b2f', 'Living room TV', 'samsung-tv', 30, 60, 0),
 ('7828ca', 'Sonos kitchen', 'sonos-kitchen', 31, 60, 0),
 ('7828ca', 'Sonos living room', 'sonos-living', 32, 60, 0),
 ('c42996', 'Hue bridge', 'philips-hue', 40, 60, 0),
 ('60706c', 'Nest Hub', 'google-nest-hub', 41, 50, 1),
 ('842859', 'Echo Dot', None, 42, 40, 3),
 ('9c7bef', 'Printer', 'hp-officejet', 50, 60, 240),
 ('8400ec', 'Shelly washing machine', 'shellyplug-s-1a2b3c', 60, 20, 0),
 ('d48afc', None, 'esp-garden-sensor', 61, 5, 1),
 ('b04a39', 'Robot vacuum', 'roborock-s7', 62, 60, 1500),
 ('446132', 'Thermostat', 'ecobee', 63, 60, 0),
 ('f46412', 'PlayStation', 'ps5', 70, 60, 2900),
 ('601ac7', 'Switch', None, 71, 3, 400),
 ('ac5af0', None, 'lg-soundbar', 72, 2, 0),
 ('34f716', 'Garage camera', 'tapo-c210', 80, 60, 0),
 ('3a7c91', "Anna's iPhone", 'annas-iphone', 101, 60, 0),
 ('6e12f4', "Tom's phone", 'toms-pixel', 102, 60, 9),
 ('d2a8e3', None, None, 150, 1, 30),
]
macs = []
for prefix, name, host, last, first_d, last_m in D:
    mac = ':'.join([prefix[i:i+2] for i in (0, 2, 4)] + ['%02x' % random.randrange(256) for _ in range(3)])
    macs.append(mac)
    ip = f'192.168.1.{last}'
    first = ts(timedelta(days=first_d, hours=random.randrange(24)))
    c.execute("INSERT INTO devices VALUES(?,?,?,?,?,?,?)", (mac, name, host, ip, 'eth0', first, ts(timedelta(minutes=last_m))))
    c.execute("INSERT INTO arp_entries(ip_address,mac_address,hostname,interface,first_seen,last_seen,seen_count) VALUES(?,?,?,?,?,?,?)",
              (ip, mac, host, 'eth0', first, ts(timedelta(minutes=last_m)), random.randrange(50, 9000)))
    if first_d <= 30:
        c.execute("INSERT INTO arp_events(event_type,ip_address,mac_address,hostname,interface,timestamp,description) VALUES('NEW_DEVICE',?,?,?,?,?,?)",
                  (ip, mac, host, 'eth0', first, f'New device {mac} at {ip}'))
# a phone that came back on another address, and an address that changed hands
c.execute("INSERT INTO arp_events(event_type,ip_address,mac_address,hostname,interface,timestamp,description) VALUES('NEW_ENTRY','192.168.1.143',?,'toms-pixel','eth0',?,?)",
          (macs[24], ts(timedelta(days=2, hours=5)), f'{macs[24]} now also at 192.168.1.143'))
c.execute("INSERT INTO arp_events(event_type,ip_address,mac_address,hostname,interface,old_mac_address,timestamp,description) VALUES('MAC_CHANGE','192.168.1.150',?,NULL,'eth0',?,?,?)",
          (macs[25], macs[20], ts(timedelta(hours=20)), '192.168.1.150 moved to another device'))
c.execute("INSERT INTO arp_events(event_type,ip_address,mac_address,hostname,interface,timestamp,description) VALUES('NEW_ENTRY','192.168.1.21',?,'lt-4471','eth0',?,?)",
          (macs[7], ts(timedelta(days=4, hours=2)), f'{macs[7]} now also at 192.168.1.21'))
# outages
for d, mins in ((3.4, 12.6), (11.2, 4.2), (26.7, 47)):
    s = now - timedelta(days=d)
    c.execute("INSERT INTO outages(started_at,last_failed_at,ended_at) VALUES(?,?,?)",
              (ts(now - s), ts(now - s - timedelta(minutes=mins)), ts(now - s - timedelta(minutes=mins))))
# speed tests every 6 hours for 90 days, a dip during the evenings and one bad week
for i in range(90 * 4):
    t = now - timedelta(hours=6 * i + 1.5)
    if 3.35 <= i / 4 <= 3.45:
        c.execute("INSERT INTO speedtest_results(timestamp,status,error_message) VALUES(?, 'failed', 'Unable to connect to servers')", (ts(now - t),))
        continue
    evening = t.hour in (18, 19, 20, 21)
    slow = 0.72 if 14 <= i / 4 <= 17 else 1
    down = (920 - (180 if evening else 0)) * slow + random.gauss(0, 25)
    up = 480 * slow + random.gauss(0, 12) - (40 if evening else 0)
    c.execute("INSERT INTO speedtest_results(timestamp,download_mbps,upload_mbps,ping_ms,server_name,server_location,server_country,isp,status,data_used_gb) VALUES(?,?,?,?,?,?,?,?,'success',?)",
              (ts(now - t), round(down, 1), round(up, 1), round(random.uniform(7, 11), 1), 'Example Hosting', 'Amsterdam', 'Netherlands', 'Example Networks', 1.4))
# a ping every 15 minutes for the last 21 days, missing during the outage
out = now - timedelta(days=3.4)
for i in range(21 * 96):
    t = now - timedelta(minutes=15 * i + 4)
    if out - timedelta(minutes=13) <= t <= out:
        c.execute("INSERT INTO ping_results(timestamp,ping_ms) VALUES(?,NULL)", (ts(now - t),)); continue
    h = t.hour + t.minute / 60
    p = 8.5 + 2.5 * max(0, math.sin((h - 15) / 8 * math.pi)) + random.expovariate(1.2) + random.gauss(0, 0.4) + (1.5 if 14 <= i / 96 <= 17 else 0)
    c.execute("INSERT INTO ping_results(timestamp,ping_ms) VALUES(?,?)", (ts(now - t), round(p, 1)))
c.commit(); c.close()
print('mock ok')
