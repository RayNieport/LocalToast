FROM python:3.13-slim

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Install System Dependencies
# - --no-install-recommends keeps the attack surface (and CVE count) minimal
# - apt-get upgrade patches the base image packages (nginx, libc6, krb5, zlib, ...)
#   to the latest Debian security releases, so every weekly rebuild is scanned clean.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        nginx \
        supervisor \
        curl \
    && apt-get upgrade -y \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Install Hugo Extended
# Pinned and checksum-verified against the upstream release checksums.
# Uses .tar.gz (not .deb) because Hugo >= 0.170 no longer publishes an
# extended arm64 .deb, which would break the linux/arm64 image build.
ARG HUGO_VER="0.171.2"
ARG TARGETARCH
RUN set -eux; \
    ARCH="${TARGETARCH:-amd64}"; \
    case "$ARCH" in \
        amd64|arm64) ;; \
        *) echo "Unsupported architecture: $ARCH" >&2; exit 1 ;; \
    esac; \
    FILE="hugo_extended_${HUGO_VER}_linux-${ARCH}.tar.gz"; \
    BASE="https://github.com/gohugoio/hugo/releases/download/v${HUGO_VER}"; \
    curl -fsSL -o "/tmp/${FILE}" "${BASE}/${FILE}"; \
    curl -fsSL -o /tmp/checksums.txt "${BASE}/hugo_${HUGO_VER}_checksums.txt"; \
    grep -E "^[0-9a-f]+  hugo_extended_${HUGO_VER}_linux-${ARCH}\.tar\.gz$" /tmp/checksums.txt > /tmp/checksum.txt; \
    (cd /tmp && sha256sum --check checksum.txt); \
    tar -xzf "/tmp/${FILE}" -C /usr/local/bin hugo; \
    chmod 0755 /usr/local/bin/hugo; \
    rm -f "/tmp/${FILE}" /tmp/checksums.txt /tmp/checksum.txt; \
    hugo version

# Python Setup
# pip is kept current because its vendored libraries (urllib3, msgpack) ship in
# the image and are reported by vulnerability scanners.
WORKDIR /app
RUN pip install --no-cache-dir --upgrade pip
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Create Non-Root User
RUN useradd -m -u 1000 toast

# Configuration Setup
RUN rm /etc/nginx/sites-enabled/default
COPY nginx.conf /etc/nginx/nginx.conf
COPY supervisord.conf /etc/supervisor/conf.d/supervisord.conf

# Copy LocalToast Source
COPY . /app
RUN chmod +x /app/entrypoint.sh

# Prepare Directories
RUN mkdir -p /app/site/content/recipes /app/site/public /var/log/supervisor /var/run/supervisor /var/run/nginx \
    && chown -R toast:toast /app \
    && chown -R toast:toast /var/log/nginx \
    && chown -R toast:toast /var/lib/nginx \
    && chown -R toast:toast /var/log/supervisor \
    && chown -R toast:toast /var/run/supervisor \
    && chown -R toast:toast /var/run/nginx

# Switch to Non-Root User
USER toast

# Start via Entrypoint
ENTRYPOINT ["/app/entrypoint.sh"]
