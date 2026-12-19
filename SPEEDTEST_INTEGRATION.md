# Speedtest Integration - Summary

## ✅ What's Been Added

IWYN now includes **Internet Speed Monitoring** using speedtest-cli!

### New Files Created

1. **speedtest_monitor.py** - Background service for periodic speed testing
   - Runs speedtests at configurable intervals (default: every 6 hours)
   - Stores results in SQLite database
   - Prevents excessive testing with intelligent scheduling
   - Handles timeouts and errors gracefully

### Updated Files

2. **requirements.txt** - Added `speedtest-cli==2.1.3`

3. **dashboard.py** - Added 4 new API endpoints:
   - `/api/speedtest-results` - Get speedtest history
   - `/api/speedtest-latest` - Get most recent test
   - `/api/speedtest-stats` - Get 7-day statistics and trends
   - All endpoints include error handling

4. **templates/dashboard.html** - Enhanced dashboard with:
   - New "Internet Speed" stat card (shows latest download, upload, ping)
   - Speedtest 7-day chart panel with dual bars (download in blue, upload in pink)
   - Latest speed test result panel with detailed breakdown
   - Responsive design that works on all screen sizes
   - Legend showing averages

5. **Dockerfile** - Updated to copy speedtest_monitor.py

6. **entrypoint.sh** - Updated to start speedtest monitor service

7. **docker-compose.yml** - Added `SPEEDTEST_INTERVAL_HOURS=6` environment variable

8. **README.md** - Added speedtest documentation including:
   - Speedtest in features list
   - Database schema for speedtest_results table
   - API endpoint documentation with examples
   - Environment variable documentation
   - Performance tuning tips

---

## 🚀 Dashboard Features

### Statistics Card
New 4th card showing:
- **Download Speed** (Mbps) - Large, prominent number
- **Upload Speed** (Mbps) - Smaller display
- **Ping** (ms) - Latency indicator

### Speedtest Chart Panel
- **7-Day History** with dual bars per day
- Blue bars = Download speed (darker, more prominent)
- Pink bars = Upload speed (lighter, background)
- Hover tooltips showing exact values
- Legend with 7-day averages
- Test count and average ping displayed

### Latest Speed Test Panel
- **Download Speed** with Mbps unit
- **Upload Speed** with Mbps unit
- **Ping Latency** with ms unit
- Timestamp of test run
- Error display if test failed

---

## 📊 Database Integration

### New speedtest_results Table

```sql
CREATE TABLE speedtest_results (
    id INTEGER PRIMARY KEY,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    download_mbps REAL,
    upload_mbps REAL,
    ping_ms REAL,
    server_name TEXT,
    server_location TEXT,
    server_country TEXT,
    isp TEXT,
    status TEXT,              -- 'success' or 'error'
    error_message TEXT,
    data_used_gb REAL
)
```

**Indexed on**: timestamp DESC (for fast chronological queries)

---

## ⚙️ Configuration

### Environment Variables

#### SPEEDTEST_INTERVAL_HOURS
- **Default**: `6` hours
- **Purpose**: How often to run speedtest
- **Min**: 1 hour (testing every hour would be excessive)
- **Max**: 24+ hours (reasonable for daily checks)
- **Example**: `SPEEDTEST_INTERVAL_HOURS=12` for twice daily

**Set in docker-compose.yml:**
```yaml
environment:
  - SPEEDTEST_INTERVAL_HOURS=6
```

### Smart Scheduling

The speedtest monitor is intelligent:
- ✅ Starts first test immediately on container startup
- ✅ Checks every minute if interval has passed
- ✅ Only runs if previous test was successful
- ✅ Stores failed tests and retries them after 30 minutes
- ✅ Prevents network flooding from multiple tests

---

## 📈 How It Works

### Startup Flow
```
Container starts
    ↓
speedtest_monitor.py starts
    ↓
Checks if speedtest_results table exists (creates if not)
    ↓
Runs first test immediately
    ↓
Results stored in SQLite database
    ↓
Enters monitoring loop (checks every 60 seconds if interval passed)
```

### Test Flow
```
speedtest_monitor checks if interval passed
    ↓ (Yes)
Runs speedtest-cli command (~2-3 minutes typical)
    ↓
Parses results (download, upload, ping)
    ↓
Stores in SQLite database
    ↓
Logs results to container stdout
    ↓
Waits for next interval
```

---

## 🌐 API Endpoints

### Get All Test Results
```
GET /api/speedtest-results?limit=30
```
Returns last 30 tests (or specified limit)

**Response:**
```json
[
  {
    "id": 1,
    "timestamp": "2025-02-26T10:30:45",
    "download_mbps": 150.25,
    "upload_mbps": 45.80,
    "ping_ms": 12.5,
    "server_name": "speedtest.server.com",
    "status": "success"
  },
  ...
]
```

### Get Latest Test
```
GET /api/speedtest-latest
```
Returns the most recent successful test

**Response:**
```json
{
  "id": 28,
  "timestamp": "2025-02-26T22:15:30",
  "download_mbps": 148.50,
  "upload_mbps": 44.20,
  "ping_ms": 13.2,
  "status": "success"
}
```

### Get Statistics & Trends
```
GET /api/speedtest-stats
```
Returns 7-day statistics and daily trends

**Response:**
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
    },
    ...
  ]
}
```

---

## 🔍 Querying Results

### Via SQLite

```bash
# View all tests
sqlite3 /var/lib/arpwatch/arp.db \
  "SELECT timestamp, download_mbps, upload_mbps, ping_ms FROM speedtest_results ORDER BY timestamp DESC;"

# Get 7-day average
sqlite3 /var/lib/arpwatch/arp.db \
  "SELECT AVG(download_mbps) as avg_download, AVG(upload_mbps) as avg_upload FROM speedtest_results WHERE timestamp > datetime('now', '-7 days');"

# Find slowest test
sqlite3 /var/lib/arpwatch/arp.db \
  "SELECT timestamp, download_mbps FROM speedtest_results ORDER BY download_mbps ASC LIMIT 1;"
```

### Via Dashboard API

```bash
# Get latest result
curl http://localhost:5000/api/speedtest-latest

# Get statistics
curl http://localhost:5000/api/speedtest-stats

# Get all results
curl http://localhost:5000/api/speedtest-results?limit=50
```

---

## 🛞 Performance Considerations

### Network Impact
- **Speedtest Duration**: 2-3 minutes per test (typical)
- **Data Used**: ~1GB per test (downloads/uploads large files)
- **Bandwidth**: Uses most of your available bandwidth
- **Network Load**: Can impact other devices while running

### Optimization Tips

**1. Adjust Test Frequency**
```yaml
# Less frequent (once per day)
- SPEEDTEST_INTERVAL_HOURS=24

# More frequent (every 4 hours)
- SPEEDTEST_INTERVAL_HOURS=4
```

**2. Schedule During Off-Hours**
- Set initial container start time during low-usage periods
- First test runs immediately, then next tests after interval

**3. Trim Old Data**
```bash
# Delete tests older than 90 days
docker exec -it arpwatch sqlite3 /var/lib/arpwatch/arp.db \
  "DELETE FROM speedtest_results WHERE timestamp < datetime('now', '-90 days');"
```

---

## 🆘 Troubleshooting

### No speedtest results appearing
**Cause**: First test hasn't run yet or speedtest-cli not installed properly

**Solution**:
```bash
# Check container logs
docker-compose logs | grep -i speedtest

# Wait 5 minutes for first test to complete
# Check again
curl http://localhost:5000/api/speedtest-latest
```

### Speedtest keeps failing
**Cause**: Network issues, firewall, or speedtest-cli problem

**Solution**:
```bash
# Test speedtest manually in container
docker exec -it arpwatch speedtest --simple

# Check logs for error messages
docker-compose logs | grep -i error
```

### Dashboard shows "No speedtest data available"
**Cause**: Database table exists but no successful tests yet

**Solution**:
1. Wait for 6+ hours (or configured interval)
2. Check if container is running: `docker ps`
3. Check if DB file exists: `docker exec arpwatch ls -la /var/lib/arpwatch/`

### Speedtest takes too long / times out
**Cause**: Slow internet or network congestion

**Solution**:
1. Increase timeout in speedtest_monitor.py (line 55): `timeout=600`
2. Run during less busy times
3. Increase interval between tests

---

## 📦 What's Getting Stored

**Per Speedtest**: ~1 row in database = ~100-200 bytes
- With 4 tests per day: ~400 bytes/day
- With 30 tests per month: ~6-8 KB/month
- After 1 year: ~80-100 KB (very small!)

**Database Size**: SQLite database is extremely efficient
- ARP entries: ~1-2 KB per entry
- Total database typically: <10 MB after months of operation

---

## 🎯 Next Steps

1. **Rebuild Docker image**:
   ```bash
   docker-compose build
   docker-compose up -d
   ```

2. **Wait for first speedtest** (5-10 minutes)

3. **View results** at http://localhost:5000

4. **Adjust interval** if needed in docker-compose.yml

5. **Monitor** with `docker-compose logs -f`

---

## 📝 Customization Ideas

1. **Webhook notifications**: Alert when speed drops below threshold
2. **Speed degradation detection**: Track when speeds consistently drop
3. **ISP performance trending**: Compare your speeds over time
4. **Automated restart**: Restart router when speed too slow
5. **Historical analysis**: Export data for trend analysis
6. **Email reports**: Send weekly/monthly speed reports

---

**Speedtest Integration Complete!** 🚀

IWYN now monitors both your local network and internet connection!
