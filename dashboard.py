#!/usr/bin/env python3
"""
IWYN Dashboard
Web interface for viewing ARP monitoring data
"""

from flask import Flask, render_template, jsonify, request, send_file
import ipaddress
import sqlite3
import logging

import alerts
import isp
from common import VERSION, init_db, is_private_mac, normalize_mac, vendor

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

DB_PATH = "/var/lib/arpwatch/arp.db"
DASHBOARD_PORT = 5000
DASHBOARD_HOST = "0.0.0.0"
# speedtest-cli can report a failed test as 0 Mbps. Each ping attempt that fails counts
# as an hour, which gives averages of 600,000 ms and up
VALID_SPEEDTEST = "status = 'success' AND download_mbps > 0 AND upload_mbps > 0"
PING = "CASE WHEN ping_ms < 60000 THEN ping_ms END"

def get_db_connection():
    """Get database connection"""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn

@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('dashboard.html', version=VERSION)

@app.route('/favicon.ico')
def favicon():
    """Icon for browsers that do not use the SVG icon in the page"""
    return send_file('favicon.ico', mimetype='image/x-icon')

@app.route('/api/arp-entries')
def get_arp_entries():
    """Get all addresses; 'online' = seen in the last 15 minutes, 'recent' = new in the last 7 days"""
    try:
        with get_db_connection() as conn:
            cursor = conn.execute(
                """
                SELECT id, ip_address, mac_address, hostname, interface,
                       first_seen, last_seen, seen_count,
                       last_seen > datetime('now', '-15 minutes') AS online,
                       first_seen > datetime('now', '-7 days') AS recent
                FROM arp_entries
                ORDER BY last_seen DESC
                """
            )
            entries = [dict(row) for row in cursor.fetchall()]
            return jsonify({
                'entries': entries,
                'total': len(entries),
                'new_count': sum(e['recent'] for e in entries)
            })
    except Exception as e:
        logger.error(f"Error fetching ARP entries: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/devices')
def get_devices():
    """Get all devices (one per MAC address) with their current addresses"""
    try:
        with get_db_connection() as conn:
            addresses = {}
            for row in conn.execute(
                "SELECT mac_address, ip_address FROM arp_entries ORDER BY last_seen DESC, ip_address"
            ):
                addresses.setdefault(row['mac_address'], []).append(row['ip_address'])
            cursor = conn.execute(
                """
                SELECT mac_address, name, hostname, ip_address, interface, first_seen, last_seen,
                       last_seen > datetime('now', '-15 minutes') AS online,
                       first_seen > datetime('now', '-7 days') AS recent
                FROM devices
                ORDER BY last_seen DESC
                """
            )
            devices = []
            for row in cursor.fetchall():
                device = dict(row)
                mac = device['mac_address']
                others = [ip for ip in addresses.get(mac, []) if ip != device['ip_address']]
                device['other_addresses'] = others
                device['manufacturer'] = vendor(mac)
                device['private_mac'] = is_private_mac(mac)
                devices.append(device)
            return jsonify({'devices': devices, 'total': len(devices)})
    except Exception as e:
        logger.error(f"Error fetching devices: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/devices/<mac>/name', methods=['PUT'])
def set_device_name(mac):
    """Give a device a name; an empty name removes it"""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    if not isinstance(name, str) or len(name.strip()) > 64:
        return jsonify({'error': 'Send JSON with a name of at most 64 characters'}), 400
    try:
        with get_db_connection() as conn:
            updated = conn.execute(
                "UPDATE devices SET name = ? WHERE mac_address = ?",
                (name.strip() or None, normalize_mac(mac))
            ).rowcount
        if not updated:
            return jsonify({'error': 'Unknown device'}), 404
        return jsonify({'name': name.strip() or None})
    except Exception as e:
        logger.error(f"Error naming device: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/outages')
def get_outages():
    """Get internet outages, newest first; ended_at is null while one is going on"""
    try:
        days = request.args.get('days', 30, type=int)
        with get_db_connection() as conn:
            cursor = conn.execute(
                """
                SELECT id, started_at, ended_at,
                       CAST(ROUND((julianday(COALESCE(ended_at, 'now')) - julianday(started_at)) * 86400) AS INTEGER)
                           AS duration_seconds
                FROM outages
                WHERE COALESCE(ended_at, datetime('now')) > datetime('now', ?)
                ORDER BY started_at DESC
                """,
                (f'-{days} days',)
            )
            return jsonify([dict(row) for row in cursor.fetchall()])
    except Exception as e:
        logger.error(f"Error fetching outages: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/status')
def get_status():
    """Get the internet provider and the state of the alerts; never includes the webhook address"""
    try:
        with get_db_connection() as conn:
            pending = conn.execute("SELECT COUNT(*) FROM alerts WHERE status = 'pending'").fetchone()[0]
            error = conn.execute(
                "SELECT last_error FROM alerts WHERE status = 'pending' AND last_error IS NOT NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            learning = conn.execute(
                "SELECT value FROM meta WHERE key = 'learning_until' AND value > datetime('now')"
            ).fetchone()
            provider = isp.current(conn)
            return jsonify({
                'isp': provider and {'name': provider['name'], 'asn': provider['asn'], 'owner': provider['holder']},
                'alerts_on': bool(alerts.webhook_url()),
                'alerts_pending': pending,
                'alerts_error': error[0] if error else None,
                'learning_until': learning[0] if learning else None
            })
    except Exception as e:
        logger.error(f"Error fetching status: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/arp-events')
def get_arp_events():
    """Get ARP events, newest first. Filters: type, days, q (a full IP address matches exactly)"""
    try:
        where, params = ['1 = 1'], []
        event_type = request.args.get('type', '')
        if event_type:
            where.append('event_type = ?')
            params.append(event_type)
        days = request.args.get('days', 0, type=int)
        if days > 0:
            where.append("timestamp > datetime('now', ?)")
            params.append(f'-{days} days')
        query = request.args.get('q', '').strip()
        if query:
            try:
                ipaddress.ip_address(query)
                where.append('ip_address = ?')
                params.append(query)
            except ValueError:
                where.append(
                    '(ip_address LIKE ? OR mac_address LIKE ? OR old_mac_address LIKE ? OR hostname LIKE ?'
                    ' OR mac_address IN (SELECT mac_address FROM devices WHERE name LIKE ?))'
                )
                params += [f'%{query}%'] * 5
        limit = min(max(request.args.get('limit', 100, type=int), 1), 1000)
        offset = max(request.args.get('offset', 0, type=int), 0)
        condition = ' AND '.join(where)

        with get_db_connection() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM arp_events WHERE {condition}", params
            ).fetchone()[0]
            cursor = conn.execute(
                f"""
                SELECT id, event_type, ip_address, mac_address, hostname,
                       interface, old_mac_address, timestamp, description,
                       (SELECT name FROM devices d WHERE d.mac_address = arp_events.mac_address) AS name
                FROM arp_events
                WHERE {condition}
                ORDER BY timestamp DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                params + [limit, offset]
            )
            return jsonify({'events': [dict(row) for row in cursor.fetchall()], 'total': total})
    except Exception as e:
        logger.error(f"Error fetching ARP events: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/stats')
def get_stats():
    """Get dashboard statistics"""
    try:
        with get_db_connection() as conn:
            # Total entries
            total = conn.execute(
                "SELECT COUNT(*) FROM arp_entries"
            ).fetchone()[0]
            
            # New entries
            new_count = conn.execute(
                "SELECT COUNT(*) FROM arp_entries WHERE is_new = 1"
            ).fetchone()[0]
            
            # Recent events (last 24 hours)
            recent = conn.execute(
                """
                SELECT COUNT(*) FROM arp_events
                WHERE timestamp > datetime('now', '-1 day')
                """
            ).fetchone()[0]
            
            # Timeline of entries in last 7 days
            timeline = conn.execute(
                """
                SELECT DATE(first_seen) as date, COUNT(*) as count
                FROM arp_entries
                WHERE first_seen > datetime('now', '-7 days')
                GROUP BY DATE(first_seen)
                ORDER BY date DESC
                """
            )
            timeline_data = [dict(row) for row in timeline.fetchall()]
            
            # Top interfaces
            interfaces = conn.execute(
                """
                SELECT interface, COUNT(*) as count
                FROM arp_entries
                WHERE interface IS NOT NULL
                GROUP BY interface
                ORDER BY count DESC
                """
            )
            interface_data = [dict(row) for row in interfaces.fetchall()]
            
            return jsonify({
                'total_entries': total,
                'new_entries': new_count,
                'recent_events': recent,
                'timeline': timeline_data,
                'interfaces': interface_data
            })
    except Exception as e:
        logger.error(f"Error fetching stats: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/search')
def search():
    """Search ARP entries by IP or MAC"""
    try:
        query = request.args.get('q', '').strip()
        if not query or len(query) < 2:
            return jsonify({'error': 'Query too short'}), 400
        
        with get_db_connection() as conn:
            cursor = conn.execute(
                """
                SELECT id, ip_address, mac_address, hostname, interface,
                       is_new, first_seen, last_seen, seen_count
                FROM arp_entries
                WHERE ip_address LIKE ? OR mac_address LIKE ? OR hostname LIKE ?
                ORDER BY last_seen DESC
                """,
                (f'%{query}%', f'%{query}%', f'%{query}%')
            )
            results = [dict(row) for row in cursor.fetchall()]
            return jsonify(results)
    except Exception as e:
        logger.error(f"Error searching: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/speedtest-results')
def get_speedtest_results():
    """Get speedtest results, newest first: the last 'limit' tests, or all tests in the last 'days'"""
    try:
        days = request.args.get('days', 0, type=int)
        limit = request.args.get('limit', -1 if days > 0 else 30, type=int)
        since = f'-{days} days' if days > 0 else '-100 years'
        with get_db_connection() as conn:
            cursor = conn.execute(
                f"""
                SELECT id, timestamp, download_mbps, upload_mbps, {PING} AS ping_ms,
                       server_name, server_location, isp, error_message,
                       CASE WHEN {VALID_SPEEDTEST} THEN 'success' ELSE 'error' END AS status
                FROM speedtest_results
                WHERE timestamp > datetime('now', ?)
                ORDER BY timestamp DESC
                LIMIT ?
                """,
                (since, limit)
            )
            return jsonify([dict(row) for row in cursor.fetchall()])
    except Exception as e:
        logger.error(f"Error fetching speedtest results: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/ping-results')
def get_ping_results():
    """Get pings, oldest first: each one up to 7 days, the average per hour for longer periods.
    Before the first separate ping, the pings of the speed tests are used"""
    try:
        days = request.args.get('days', 30, type=int)
        columns, group = ("timestamp, ping_ms, source", "") if days <= 7 else (
            "MAX(timestamp) AS timestamp, AVG(ping_ms) AS ping_ms, source", "GROUP BY source, substr(timestamp, 1, 13)")
        with get_db_connection() as conn:
            cursor = conn.execute(
                f"""
                SELECT {columns} FROM (
                    SELECT timestamp, ping_ms, 'ping' AS source FROM ping_results
                    UNION ALL
                    SELECT timestamp, {PING}, 'speedtest' FROM speedtest_results
                    WHERE {VALID_SPEEDTEST}
                      AND timestamp < COALESCE((SELECT MIN(timestamp) FROM ping_results), '9999-12-31')
                )
                WHERE timestamp > datetime('now', ?) {group} ORDER BY timestamp
                """,
                (f'-{days} days',)
            )
            return jsonify([dict(row) for row in cursor.fetchall()])
    except Exception as e:
        logger.error(f"Error fetching ping results: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/speedtest-latest')
def get_speedtest_latest():
    """Get latest speedtest result"""
    try:
        with get_db_connection() as conn:
            cursor = conn.execute(
                f"""
                SELECT id, timestamp, download_mbps, upload_mbps, {PING} AS ping_ms,
                       server_name, server_location, isp, status, error_message
                FROM speedtest_results
                WHERE {VALID_SPEEDTEST}
                ORDER BY timestamp DESC
                LIMIT 1
                """
            )
            result = cursor.fetchone()
            if result:
                return jsonify(dict(result))
            return jsonify(None)
    except Exception as e:
        logger.error(f"Error fetching latest speedtest: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/speedtest-stats')
def get_speedtest_stats():
    """Get speedtest statistics"""
    try:
        with get_db_connection() as conn:
            # Last 7 days stats
            cursor = conn.execute(
                f"""
                SELECT 
                    AVG(download_mbps) as avg_download,
                    AVG(upload_mbps) as avg_upload,
                    AVG({PING}) as avg_ping,
                    MIN(download_mbps) as min_download,
                    MAX(download_mbps) as max_download,
                    COUNT(*) as test_count
                FROM speedtest_results
                WHERE {VALID_SPEEDTEST} AND timestamp > datetime('now', '-7 days')
                """
            )
            stats_row = cursor.fetchone()
            
            if stats_row:
                stats = dict(stats_row)
            else:
                stats = {
                    'avg_download': None,
                    'avg_upload': None,
                    'avg_ping': None,
                    'min_download': None,
                    'max_download': None,
                    'test_count': 0
                }
            
            # Get daily averages for chart
            cursor = conn.execute(
                f"""
                SELECT DATE(timestamp) as date,
                       AVG(download_mbps) as avg_download,
                       AVG(upload_mbps) as avg_upload
                FROM speedtest_results
                WHERE {VALID_SPEEDTEST} AND timestamp > datetime('now', '-7 days')
                GROUP BY DATE(timestamp)
                ORDER BY date ASC
                """
            )
            daily_data = [dict(row) for row in cursor.fetchall()]
            
            stats['daily_data'] = daily_data
            return jsonify(stats)
    except Exception as e:
        logger.error(f"Error fetching speedtest stats: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/dbviewer')
def dbviewer():
    """Render the DB viewer UI"""
    return render_template('dbviewer.html')

@app.route('/dbviewer/api/tables')
def dbviewer_tables():
    """Return list of tables with row counts"""
    try:
        with get_db_connection() as conn:
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name;")
            tables = [row['name'] for row in cursor.fetchall()]
            out = []
            for t in tables:
                try:
                    cnt = conn.execute(f"SELECT COUNT(*) as c FROM \"{t}\"").fetchone()[0]
                except Exception:
                    cnt = None
                out.append({'name': t, 'count': cnt})
            return jsonify({'tables': out})
    except Exception as e:
        logger.error(f"Error listing tables: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/dbviewer/api/query', methods=['POST'])
def dbviewer_query():
    """Run read-only SELECT queries (for debugging only)"""
    try:
        data = request.get_json() or {}
        sql = data.get('sql', '').strip()
        if not sql.lower().startswith('select'):
            return jsonify({'error': 'Only SELECT statements are allowed'}), 400
        # Basic safety: disallow semicolons to avoid multiple statements
        if ';' in sql.replace(';;',''):
            # allow semicolon only if part of comments; simple heuristic
            return jsonify({'error': 'Multiple statements are not allowed'}), 400
        with get_db_connection() as conn:
            cursor = conn.execute(sql)
            cols = [d[0] for d in cursor.description] if cursor.description else []
            rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
            return jsonify({'rows': rows})
    except Exception as e:
        logger.exception('DB viewer query error')
        return jsonify({'error': str(e)}), 500

@app.route('/health')
def health():
    """Health check endpoint"""
    return jsonify({'status': 'healthy'})

if __name__ == '__main__':
    init_db()
    logger.info(f"Starting IWYN Dashboard on {DASHBOARD_HOST}:{DASHBOARD_PORT}")
    app.run(host=DASHBOARD_HOST, port=DASHBOARD_PORT, debug=False)
