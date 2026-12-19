#!/bin/bash
#
# IWYN - Setup Verification Script
# Run this to verify your Docker setup is working correctly
#

set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo "================================"
echo "IWYN - Setup Verification"
echo "================================"
echo ""

# Check Docker
echo -n "Checking Docker installation... "
if command -v docker &> /dev/null; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC}"
    echo "Docker not found. Please install Docker first."
    exit 1
fi

# Check Docker Compose
echo -n "Checking Docker Compose... "
if command -v docker-compose &> /dev/null; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC}"
    echo "Docker Compose not found. Please install Docker Compose."
    exit 1
fi

# Check docker-compose.yml exists
echo -n "Checking docker-compose.yml... "
if [ -f "docker-compose.yml" ]; then
    echo -e "${GREEN}✓${NC}"
else
    echo -e "${RED}✗${NC}"
    echo "docker-compose.yml not found in current directory."
    exit 1
fi

# Check required files
echo ""
echo "Checking required files..."
required_files=("Dockerfile" "entrypoint.sh" "arp_collector.py" "dashboard.py" "requirements.txt" "templates/dashboard.html" "README.md")

for file in "${required_files[@]}"; do
    echo -n "  $file... "
    if [ -f "$file" ]; then
        echo -e "${GREEN}✓${NC}"
    else
        echo -e "${RED}✗${NC}"
        echo "    ERROR: Missing $file"
    fi
done

echo ""
echo "Checking network interfaces..."

# List interfaces
echo "Available interfaces:"
if command -v ip &> /dev/null; then
    ip link show | grep "^[0-9]:" | awk -F: '{print "  " $2}' | sed 's/^ *//'
elif command -v ifconfig &> /dev/null; then
    ifconfig | grep "^[^ ]" | awk '{print "  " $1}'
fi

echo ""
echo "================================"
echo "Setup Verification Complete!"
echo "================================"
echo ""
echo "Next steps:"
echo "1. Edit docker-compose.yml and set your INTERFACES"
echo "2. Run: docker-compose build"
echo "3. Run: docker-compose up -d"
echo "4. Visit: http://localhost:5000"
echo ""
