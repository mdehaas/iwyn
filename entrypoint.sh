#!/bin/sh
set -e

# Set timezone if TZ environment variable is provided
if [ -n "$TZ" ]; then
    echo "Setting timezone to $TZ"
    cp /usr/share/zoneinfo/$TZ /etc/localtime
    echo $TZ > /etc/timezone
fi

# Ensure the data directory exists
mkdir -p /var/lib/arpwatch

# Store all background process PIDs
pids=""

echo "=========================================="
echo "IWYN - Startup"
echo "=========================================="
echo "Timezone: $TZ"
echo "Interfaces: $INTERFACES"
echo "Flask Port: $FLASK_PORT"
echo ""

# Start arpwatch instances for each interface
echo "Starting arpwatch instances..."
for INTF in $INTERFACES; do
    echo "  - Interface: $INTF"
    
    # Arpwatch will fail if its database file doesn't exist
    DAT_FILE="/var/lib/arpwatch/arp-${INTF}.dat"
    if [ ! -f "$DAT_FILE" ]; then
        touch "$DAT_FILE"
        chown daemon:daemon "$DAT_FILE" 2>/dev/null || true
    fi
    
    # Run arpwatch
    # -i: interface
    # -f: data file
    # -d: debug mode (stays in foreground, logs to stderr)
    arpwatch -i "$INTF" -f "$DAT_FILE" -d &
    
    # Store the PID of the background process
    pids="$pids $!"
done

# Start ARP collector (monitors system arp cache and stores in SQLite)
echo ""
echo "Starting ARP collector service..."
python3 /app/arp_collector.py &
pids="$pids $!"
echo "  - ARP Collector started (PID: $!)"

# Start speedtest monitor (periodically tests internet speed)
echo ""
echo "Starting Speedtest monitor..."
python3 /app/speedtest_monitor.py &
pids="$pids $!"
echo "  - Speedtest Monitor started (PID: $!)"

# Start outage monitor (checks the internet connection every minute)
echo ""
python3 /app/outage_monitor.py &
pids="$pids $!"
echo "  - Outage Monitor started (PID: $!)"

# Start alert sender (webhook)
python3 /app/alerts.py &
pids="$pids $!"
echo "  - Alerts started (PID: $!)"

# Start Flask dashboard
echo ""
echo "Starting Flask dashboard..."
cd /app
python3 /app/dashboard.py &
pids="$pids $!"
echo "  - Flask Dashboard started on http://0.0.0.0:$FLASK_PORT (PID: $!)"

echo ""
echo "=========================================="
echo "All services started successfully!"
echo "Dashboard: http://localhost:5000"
echo "=========================================="
echo ""

# Function to handle signals and cleanup
cleanup() {
    echo ""
    echo "Received shutdown signal..."
    for pid in $pids; do
        if kill -0 $pid 2>/dev/null; then
            echo "Stopping PID: $pid"
            kill $pid 2>/dev/null || true
        fi
    done
    exit 0
}

# Register cleanup function for SIGTERM and SIGINT
trap cleanup TERM INT

# Wait for all background processes
# If any process exits, we'll exit too
for pid in $pids; do
    wait $pid 2>/dev/null || true
done

echo "All services stopped."
exit 0
