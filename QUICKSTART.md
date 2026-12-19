# IWYN - Quick Start Guide

## 🚀 Getting Started (5 minutes)

### Step 1: Build the Docker Image
```bash
cd /path/to/iwyn
docker-compose build
```

### Step 2: Configure Your Interfaces
Edit `docker-compose.yml` and update the INTERFACES variable:
```yaml
environment:
  - INTERFACES=eth0 wlan0  # Your interfaces here
  - TZ=Europe/Amsterdam     # Your timezone
```

To find your interfaces:
- **Linux**: `ip link show`
- **macOS**: `ifconfig`
- **Windows (WSL)**: `ip link show`

### Step 3: Start the Service
```bash
docker-compose up -d
```

### Step 4: Open Dashboard
Visit: **http://localhost:5000**

You should see the dashboard loading with statistics!

---

## 📖 Understanding the Dashboard

- **Devices**: every device found, with search, filters and online status
- **Events**: new devices, new addresses and changed MAC addresses
- **Internet**: outages, and download, upload and ping over time

See [README.md](./README.md) for details.

---

## 🔍 Quick Commands

### View Live Logs
```bash
docker-compose logs -f
```

### Check Data in Database
```bash
docker exec -it arpwatch sqlite3 /var/lib/arpwatch/arp.db
```

Then at the sqlite prompt:
```sql
-- See all entries
SELECT ip_address, mac_address, hostname, last_seen FROM arp_entries ORDER BY last_seen DESC;

-- See recent events
SELECT event_type, ip_address, timestamp FROM arp_events ORDER BY timestamp DESC LIMIT 20;

-- Exit
.exit
```

### Stop Service
```bash
docker-compose down
```

### Clean Everything (Remove Data)
```bash
docker-compose down -v
```

---

## 💡 Common Tasks

### Monitor Different Interfaces
Edit `docker-compose.yml` → `INTERFACES` line

### Change Dashboard Port
Edit `docker-compose.yml`:
```yaml
ports:
  - "8080:5000"  # Access on http://localhost:8080
```

### Change Timezone
Edit `docker-compose.yml` → `TZ` line
[See full timezone list](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones)

### Export Data
Click "Export JSON" on the Devices tab to download ARP data

---

## 🐛 Troubleshooting

| Problem | Solution |
|---------|----------|
| "404 Not Found" when opening http://localhost:5000 | Wait 10 seconds for Flask to start, check `docker-compose logs` |
| No ARP entries appearing | Verify interfaces are correct with `ip link show` |
| Can't access dashboard from another computer | Check firewall, try `http://<your-ip>:5000` |
| Database keeps growing too large | You can manually delete old events with SQL |
| Permission denied when stopping | Use `sudo docker-compose down` |

---

## 📚 Next Steps

- Read [README.md](./README.md) for full documentation
- Review [arp_collector.py](./arp_collector.py) to understand how data is collected
- Check SQL examples in README under "Access the database directly"

---

**Enjoy monitoring your network! 🎉**
