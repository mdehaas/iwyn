FROM alpine:latest

# Install arpwatch, Python, Flask, and other dependencies
RUN apk add --no-cache \
    arpwatch \
    tzdata \
    python3 \
    py3-pip \
    sqlite \
    net-tools \
    bind-tools \
    hwdata-net

# Create app directory
WORKDIR /app

# Copy requirements and install Python packages
COPY requirements.txt .
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

# Ensure the virtualenv is on PATH so `python3` and installed packages are used
ENV PATH="/opt/venv/bin:$PATH"

# Copy application files
COPY *.py LICENSE favicon.ico ./
COPY templates/ templates/
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# Default environment variables
ENV INTERFACES="eth0"
ENV TZ="UTC"
ENV FLASK_PORT="5000"

# Expose Flask dashboard port
EXPOSE 5000

# Expose a volume for persistent data (arp.db and arp.dat files)
VOLUME [ "/var/lib/arpwatch" ]

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
