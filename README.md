<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/iwyn-logo-dark.svg">
  <img src="docs/iwyn-logo-light.svg" alt="IWYN" width="240">
</picture>

# IWYN: I Watch Your Network

A containerized ARP monitoring solution that captures network ARP activity, stores it in a SQLite database, and provides a real-time web dashboard for visualization.

![The IWYN overview: summary tiles, download and upload, ping and outages](docs/screenshots/overview.png)

## 🎯 Features

- **Real-time ARP monitoring** using arpwatch on multiple network interfaces
- **SQLite database storage** for persistent data with event tracking
- **Web dashboard** accessible through any browser
- **New entry highlighting** with timestamp tracking
- **MAC address change detection** and event logging
- **Network interface statistics** and visualization
- **Internet speed monitoring** with speedtest-cli integration
- **Speed test results** stored in SQLite with 7-day trending
- **Timeline charts** showing ARP activity over time
- **JSON export** functionality for data analysis
- **Multi-interface support** for monitoring multiple network connections
- **Automatic hostname resolution** using system DNS
- **Background service** running in Docker container

## 📋 Prerequisites

- Docker and Docker Compose installed
- Access to network interfaces for ARP monitoring (requires CAP_NET_ADMIN and CAP_NET_RAW)
- Modern web browser for dashboard access

## 🚀 Quick Start

### 1. Get the Docker Image

Released versions are on Docker Hub as `mdehaas/iwyn` (amd64). To use one, replace `build: .` in `docker-compose.yml` with `image: mdehaas/iwyn:latest`.

| Tag | Follows |
|---|---|
| `0.0.11` | exactly this version |
| `0.0` | the newest 0.0.x |
| `0` | the newest 0.x |
| `latest` | the newest version |

Or build it yourself:

```bash
docker-compose build
```

### 2. Configure Interfaces

Edit `docker-compose.yml` and modify the `INTERFACES` environment variable:

```yaml
environment:
  - INTERFACES=eth0 wlan0  # Space-separated list of interfaces to monitor
  - TZ=Europe/Amsterdam     # Set your timezone
```

To list available interfaces on Linux:
```bash
ip link show
```

### 3. Start the Service

```bash
docker-compose up -d
```

The service will start in the background and:
- Monitor the specified network interfaces with arpwatch
- Collect ARP data and store it in SQLite database
- Run the Flask web dashboard on port 5000

### 4. Access the Dashboard

Open your web browser and navigate to:
```
http://localhost:5000
```

## 📊 Dashboard Features

The page refreshes itself every 30 seconds, follows the light or dark setting of your device and shows times in your own time zone.

- **Summary**: devices online (seen in the last 15 minutes), new devices and MAC changes in the last 7 days, outages in the last 30 days, latest speed test
- **Overview** (opens first): internet provider, outages, and download, upload and ping over time. Periods longer than 30 days show the average per day; every test is listed below the graphs
- **Devices**: one row per MAC address, with manufacturer. Search, filter, sort by clicking a column header, export as JSON. Click a name to change it, or an IP address to see the events of that device
- **Events**: new devices, known devices on a new address and MAC changes, filtered by period, type and text
- **Database viewer** (`/dbviewer`): run SELECT queries on the database

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/devices.png" alt="Devices tab: every device with name, IP address, manufacturer and last seen"><br>Devices, with manufacturer and online status</td>
    <td width="50%"><img src="docs/screenshots/events.png" alt="Events tab: new devices, new addresses and a MAC change"><br>Events: new devices, new addresses and MAC changes</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/rename.png" alt="Dialog to give a device a name"><br>Give a device a name</td>
    <td><img src="docs/screenshots/dark.png" alt="Overview in dark mode with a tooltip on the speed graph"><br>Dark mode, with details on hover</td>
  </tr>
  <tr>
    <td colspan="2" align="center"><img src="docs/screenshots/mobile.png" alt="Overview on a phone" width="300"><br>On a phone</td>
  </tr>
</table>

The screenshots show made-up data, not a real network.

## 🔎 How devices are found

- Every 30 seconds: devices this server talked to (the kernel's neighbour table)
- Every 5 minutes: an ARP scan of each network in `INTERFACES`
- Every 15 minutes: what `arpwatch` overheard

Phones and laptops often use a random ("private") MAC address. They show as "Private address" and count as a new device when that address changes.

## 🔔 Alerts

Set `WEBHOOK_URL` to receive alerts as an HTTP POST with JSON:

```json
{
  "event": "new_device",
  "title": "New device on the network",
  "message": "New device: tv.local (Sony Corporation), 192.168.1.50 on eth0, aa:bb:cc:dd:ee:ff",
  "text": "(same as message, for Slack-like services)",
  "content": "(same as message, for Discord)",
  "timestamp": "2026-12-18T15:30:00Z",
  "data": {"ip_address": "192.168.1.50", "mac_address": "aa:bb:cc:dd:ee:ff", "...": "..."}
}
```

| Event | When | On by default |
|-------|------|---------------|
| `new_device` | A MAC address is seen for the first time | yes |
| `mac_change` | An IP address moves to another MAC address | no |
| `outage_started` | The internet is down. Only arrives during the outage if the webhook is on your own network | yes |
| `outage_ended` | The internet is back, with start, end and duration | yes |
| `isp_changed` | The connection uses another provider, such as a backup line | yes |

- Alerts that cannot be delivered are kept and retried for 3 days. If `outage_started` is still waiting when the internet returns, only `outage_ended` is sent.
- There are no `new_device` alerts in the first hour after the first start, while the existing devices are being found.
- Send a test alert: `docker compose exec arpwatch python3 /app/alerts.py test`

Home Assistant: create an automation with a Webhook trigger, use `http://<home assistant>:8123/api/webhook/<webhook id>` as `WEBHOOK_URL` and `{{ trigger.json.message }}` in the notification.

## 🌐 Outage detection

Every minute IWYN connects to three public services. If none of them answers three times in a row (about 20 to 35 seconds), an outage is recorded from the first failure. Outages shorter than a minute can be missed.

## 🏢 Internet provider

Once a day, after an outage and before each speed test, IWYN looks up which network (AS number) the connection belongs to and who owns it now, with [RIPEstat](https://stat.ripe.net) from the RIPE NCC. Names follow the official registration, so they change after a merger. RIPEstat sees your public IP address; IWYN does not store it. If a lookup fails, the last known provider stays.

A provider that uses the network of another one shows up as the owner of that network. Set your own name with `ISP_NAMES`, for example `ISP_NAMES=1136=My provider, 33915=Ziggo`. Show the provider: `docker compose exec arpwatch python3 /app/isp.py`

## 📂 File Structure

```
.
├── docker-compose.yml      # Docker Compose configuration
├── Dockerfile              # Container build definition
├── entrypoint.sh          # Container startup script
├── requirements.txt       # Python dependencies
├── arp_collector.py       # ARP data collector service
├── common.py              # Database and shared helpers
├── netscan.py             # ARP scan and other ways to see devices
├── outage_monitor.py      # Internet outage detection
├── isp.py                 # Internet provider lookup
├── alerts.py              # Webhook alerts
├── tests/                 # Unit tests
├── tools/screenshots/     # Makes the README screenshots with made-up data
├── dashboard.py           # Flask web application
├── templates/
│   └── dashboard.html     # Web dashboard interface
└── README.md             # This file
```

## 🏗️ Architecture

### Services Running in Container

1. **arpwatch** (Traditional)
   - Monitors each interface for ARP activity
   - Stores data in `.dat` files (legacy format)
   - One instance per monitored interface

2. **ARP Collector** (Python)
   - Continuously monitors system ARP cache using `arp -an`
   - Parses and stores entries in SQLite database
   - Tracks new entries and MAC address changes
   - Attempts hostname resolution for each IP

3. **Speedtest Monitor** (Python)
   - Periodically runs speedtest-cli (default: every 6 hours)
   - Stores download, upload, and ping results in SQLite
   - Tracks internet speed trends over time
   - Measures the ping separately (default: every 15 minutes), never during a speed test
   - Intervals: SPEEDTEST_INTERVAL_HOURS and PING_INTERVAL_MINUTES environment variables

4. **Flask Dashboard** (Python)
   - RESTful API endpoints for data retrieval
   - Web interface with real-time statistics
   - JSON export functionality

### Data Storage

**SQLite Database**: `/var/lib/arpwatch/arp.db`

#### Tables

**arp_entries**
- `id`: Primary key
- `ip_address`: IPv4 address
- `mac_address`: MAC address
- `hostname`: Resolved hostname (if available)
- `interface`: Network interface name
- `is_new`: Flag for new entries (1 = new, 0 = seen again since)
- `first_seen`: Timestamp of first discovery
- `last_seen`: Timestamp of most recent activity
- `seen_count`: Number of times entry was seen

**arp_events**
- `id`: Primary key
- `event_type`: Type of event (NEW_DEVICE, NEW_ENTRY, MAC_CHANGE)
- `ip_address`: IPv4 address involved
- `mac_address`: MAC address involved
- `hostname`: Resolved hostname
- `interface`: Network interface
- `old_mac_address`: Previous MAC (for MAC_CHANGE events)
- `timestamp`: When event occurred
- `description`: Human-readable description

**speedtest_results**
- `id`: Primary key
- `timestamp`: When test was run
- `download_mbps`: Download speed in Mbps
- `upload_mbps`: Upload speed in Mbps
- `ping_ms`: Ping latency in milliseconds
- `server_name`: Speedtest server name (if available)
- `server_location`: Speedtest server location (if available)
- `server_country`: Speedtest server country (if available)
- `isp`: ISP information (if available)
- `status`: Test status (success/error)
- `error_message`: Error details (if failed)
- `data_used_gb`: Data used in GB (if available)

**ping_results**
- `id`: Primary key
- `timestamp`: When the ping was measured
- `ping_ms`: Average of 5 pings in milliseconds (empty: no answer)

## 🔌 API Endpoints

All endpoints return JSON data.

### GET `/api/devices`
Returns all devices, one per MAC address: `name` (your own), `hostname`, `manufacturer`, `private_mac`, `ip_address` (latest), `other_addresses`, `interface`, `first_seen`, `last_seen`, `online`, `recent`.

### PUT `/api/devices/<mac>/name`
Names a device. Send `{"name": "Living room TV"}`; an empty name removes it.

### GET `/api/outages?days=30`
Returns outages with `started_at`, `ended_at` (null while it is going on) and `duration_seconds`.

### GET `/api/status`
The internet provider (`isp`: `name`, `asn`, registered `owner`; null if unknown) and the alerts. Returns whether alerts are on and whether any are waiting. Never includes the webhook address.

### GET `/api/arp-entries`
Returns all IP addresses. Each entry has `online` (seen in the last 15 minutes) and `recent` (new in the last 7 days); `new_count` counts the recent ones.

```json
{
  "entries": [...],
  "total": 42,
  "new_count": 3
}
```

### GET `/api/arp-events`
Returns ARP events, newest first. Optional parameters: `type` (`NEW_DEVICE`, `NEW_ENTRY` for a new address, or `MAC_CHANGE`), `days`, `q` (text; a full IP address matches exactly), `limit` (default 100, maximum 1000) and `offset`. `total` counts all matching events.

```json
{
  "events": [
    {
      "id": 1,
      "event_type": "NEW_ENTRY",
      "ip_address": "192.168.1.100",
      "mac_address": "aa:bb:cc:dd:ee:ff",
      "hostname": "mydevice.local",
      "interface": "eth0",
      "timestamp": "2025-02-26 10:30:45",
      "description": "New ARP entry discovered"
    }
  ],
  "total": 1
}
```

### GET `/api/stats`
Returns dashboard statistics.

```json
{
  "total_entries": 42,
  "new_entries": 3,
  "recent_events": 15,
  "timeline": [...],
  "interfaces": [...]
}
```

### GET `/api/search?q=<query>`
Search entries by IP, MAC, or hostname.

### GET `/health`
Health check endpoint.

### GET `/api/speedtest-results?limit=30`
Get speedtest results history. Use `days` to get every test in that period. Tests with 0 Mbps have status `error`; `ping_ms` is null when the ping failed.

```json
[
  {
    "id": 1,
    "timestamp": "2025-02-26T10:30:45",
    "download_mbps": 150.25,
    "upload_mbps": 45.80,
    "ping_ms": 12.5,
    "server_name": "speedtest.example.com",
    "status": "success"
  }
]
```

### GET `/api/ping-results?days=30`
Get ping measurements, oldest first: each one up to 7 days, the average per hour for longer periods. `ping_ms` is null when there was no answer. `source` is `ping`, or `speedtest` for the time before the first separate ping.

### GET `/api/speedtest-latest`
Get the latest speedtest result.

```json
{
  "id": 1,
  "timestamp": "2025-02-26T10:30:45",
  "download_mbps": 150.25,
  "upload_mbps": 45.80,
  "ping_ms": 12.5,
  "status": "success"
}
```

### GET `/api/speedtest-stats`
Get speedtest statistics and trends.

```json
{
  "avg_download": 145.50,
  "avg_upload": 43.20,
  "avg_ping": 13.1,
  "min_download": 120.50,
  "max_download": 160.30,
  "test_count": 28,
  "daily_data": [
    {
      "date": "2025-02-20",
      "avg_download": 142.30,
      "avg_upload": 42.50
    }
  ]
}
```

## 🐳 Docker Commands

### Start the service
```bash
docker-compose up -d
```

### Stop the service
```bash
docker-compose down
```

### View logs
```bash
docker-compose logs -f
```

### View logs for specific service
```bash
docker-compose logs -f arpwatch
```

### Access the database directly
```bash
docker exec -it arpwatch sqlite3 /var/lib/arpwatch/arp.db
```

Example queries:
```sql
-- View all entries
SELECT * FROM arp_entries ORDER BY last_seen DESC;

-- View recent events
SELECT * FROM arp_events ORDER BY timestamp DESC LIMIT 20;

-- Find MAC address changes
SELECT * FROM arp_events WHERE event_type='MAC_CHANGE';

-- Get statistics
SELECT COUNT(*) as total, COUNT(DISTINCT interface) as interfaces 
FROM arp_entries;
```

## ⚙️ Environment Variables

Configure in `docker-compose.yml`:

| Variable | Default | Description |
|----------|---------|-------------|
| `INTERFACES` | `eth0` | Space-separated list of interfaces to monitor |
| `TZ` | `UTC` | Timezone (e.g., `Europe/Amsterdam`) |
| `SCAN_INTERVAL_SECONDS` | `300` | Time between ARP scans; `0` turns scanning off |
| `WEBHOOK_URL` | | Address that receives alerts; empty turns alerts off |
| `WEBHOOK_EVENTS` | `new_device outage_started outage_ended isp_changed` | Which alerts to send |
| `ISP_NAMES` | (empty) | Your own provider names by AS number: `1136=My provider, 33915=Ziggo` |
| `OUTAGE_TARGETS` | `1.1.1.1:443 8.8.8.8:443 9.9.9.9:443` | Services used to check the internet connection |
| `FLASK_PORT` | `5000` | Port for web dashboard |
| `SPEEDTEST_INTERVAL_HOURS` | `6` | Hours between speed tests; `0` turns them off |
| `PING_INTERVAL_MINUTES` | `15` | Minutes between ping measurements (to 1.1.1.1); `0` turns them off |

## 🔐 Security Considerations

- The container requires `CAP_NET_ADMIN` and `CAP_NET_RAW` capabilities to sniff ARP packets
- The dashboard is accessible to anyone on the network on port 5000 - consider using a reverse proxy with authentication for production
- Network traffic over the dashboard is unencrypted - use HTTPS proxy for sensitive environments
- The database is stored in a Docker volume - ensure proper access controls

## 🐛 Troubleshooting

### Dashboard not accessible
- Verify port 5000 is exposed: `docker ps | grep arpwatch`
- Check firewall rules: `sudo ufw status`
- Test connection: `curl http://localhost:5000`

### No ARP entries appearing
- Verify interfaces are correct: `ip link show`
- Check if arpwatch has proper capabilities: `docker exec arpwatch cat /proc/$(pidof arpwatch)/status | grep Cap`
- Ensure network traffic is occurring on the monitored interfaces
- Check container logs: `docker-compose logs`

### Database errors
- Verify volume mounting: `docker inspect arpwatch | grep -A 5 Mounts`
- Check disk space: `df -h`
- Rebuild database: Remove `/var/lib/arpwatch/arp.db` and restart

### High memory usage
- The collector checks every 30 seconds and scans the networks every 5 minutes - this is normal
- Consider increasing `SCAN_INTERVAL_SECONDS`

## 📈 Performance Tips

1. **Scan the network less often** in `docker-compose.yml`:
   ```yaml
   environment:
     - SCAN_INTERVAL_SECONDS=600  # Scan every 10 minutes instead of 5
   ```

2. **Adjust speedtest interval** in `docker-compose.yml`:
   ```yaml
   environment:
     - SPEEDTEST_INTERVAL_HOURS=12  # Run speedtest every 12 hours instead of 6
   ```

3. **Limit database growth** with a retention policy (add to dashboard.py):
   ```sql
   DELETE FROM arp_events WHERE timestamp < datetime('now', '-30 days');
   DELETE FROM speedtest_results WHERE timestamp < datetime('now', '-90 days');
   ```

4. **Monitor resource usage**:
   ```bash
   docker stats arpwatch
   ```

## 📦 Releasing

1. Set `VERSION` in `common.py`, for example `0.0.12`, and commit it.
2. Tag that commit `0.0.12` and push the branch and the tag.

The workflow `.github/workflows/publish.yml` then builds the image, runs the unit tests and publishes it to Docker Hub. It needs the repository secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`.

## 🤝 Contributing

Bug reports, ideas and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to report a problem, build and test IWYN, and open a pull request.

## 📄 License

Copyright (C) 2026 Marcel de Haas

IWYN is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It comes without any warranty. See [LICENSE](LICENSE) for the full text.

## 📞 Support

For issues and questions:
1. Check the troubleshooting section
2. Review container logs
3. Query the SQLite database directly for diagnostics

---

**Last Updated**: February 26, 2025
