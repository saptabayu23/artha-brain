#!/usr/bin/env bash
# Artha Centralized Brain - Phase 1 server readiness check.
# Read-only: it changes nothing on the server.
# Usage: bash scripts/check_server.sh

set -u

MIN_CPU=2;  REC_CPU=4
MIN_RAM_GB=4; REC_RAM_GB=8
MIN_DISK_GB=20; REC_DISK_GB=50
DISK_PATH="${DISK_PATH:-/}"

PASS=0; WARN=0; FAIL=0
ok()   { printf '  [PASS] %s\n' "$1"; PASS=$((PASS+1)); }
warn() { printf '  [WARN] %s\n' "$1"; WARN=$((WARN+1)); }
fail() { printf '  [FAIL] %s\n' "$1"; FAIL=$((FAIL+1)); }

echo "== Artha Brain server check ($(hostname), $(date -u +%Y-%m-%dT%H:%M:%SZ)) =="

echo "-- Operating system"
if [ -r /etc/os-release ]; then
  . /etc/os-release
  ok "${PRETTY_NAME:-unknown} ($(uname -m))"
else
  warn "Cannot read /etc/os-release"
fi

echo "-- CPU"
CPU=$(nproc 2>/dev/null || echo 0)
if   [ "$CPU" -ge "$REC_CPU" ]; then ok "$CPU vCPU (recommended >= $REC_CPU)"
elif [ "$CPU" -ge "$MIN_CPU" ]; then warn "$CPU vCPU (minimum met, recommended $REC_CPU)"
else fail "$CPU vCPU (minimum $MIN_CPU)"; fi
if grep -qw avx2 /proc/cpuinfo 2>/dev/null; then ok "CPU supports AVX2 (faster embeddings)"
else warn "No AVX2 flag found; embeddings will be slower"; fi

echo "-- Memory"
TOTAL_KB=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
AVAIL_KB=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
TOTAL_GB=$(( TOTAL_KB / 1024 / 1024 ))
AVAIL_GB=$(( AVAIL_KB / 1024 / 1024 ))
if   [ "$TOTAL_GB" -ge "$REC_RAM_GB" ]; then ok "${TOTAL_GB} GB total"
elif [ "$TOTAL_GB" -ge "$((MIN_RAM_GB - 1))" ]; then warn "${TOTAL_GB} GB total (recommended $REC_RAM_GB)"
else fail "${TOTAL_GB} GB total (minimum $MIN_RAM_GB)"; fi
if [ "$AVAIL_GB" -ge 3 ]; then ok "${AVAIL_GB} GB available now"
else warn "Only ${AVAIL_GB} GB available now; other workloads may compete"; fi

echo "-- Disk ($DISK_PATH)"
FREE_GB=$(df -BG --output=avail "$DISK_PATH" | tail -n 1 | tr -dc '0-9')
if   [ "$FREE_GB" -ge "$REC_DISK_GB" ]; then ok "${FREE_GB} GB free"
elif [ "$FREE_GB" -ge "$MIN_DISK_GB" ]; then warn "${FREE_GB} GB free (recommended $REC_DISK_GB)"
else fail "${FREE_GB} GB free (minimum $MIN_DISK_GB)"; fi

echo "-- Docker"
if command -v docker >/dev/null 2>&1; then
  DV=$(docker version --format '{{.Server.Version}}' 2>/dev/null)
  if [ -n "$DV" ]; then
    MAJOR=${DV%%.*}
    if [ "$MAJOR" -ge 24 ] 2>/dev/null; then ok "Docker Engine $DV"
    else warn "Docker Engine $DV (24 or newer recommended)"; fi
  else
    fail "Docker CLI found but the daemon is not reachable (is it running? is your user in the docker group?)"
  fi
  if CV=$(docker compose version --short 2>/dev/null); then ok "Docker Compose v2 ($CV)"
  else fail "'docker compose' plugin not found (Compose v2 is required)"; fi
else
  fail "Docker is not installed"
fi

echo "-- Outbound HTTPS"
check_url() {
  local name=$1 url=$2 code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$url" 2>/dev/null)
  code=${code:-000}
  # Any HTTP status (even 401/404) proves the host is reachable; 000 or a proxy 403 on CONNECT does not.
  if [ "$code" != "000" ]; then ok "$name reachable (HTTP $code)"
  else fail "$name not reachable ($url). Check firewall or proxy."; fi
}
check_url "Vertex AI"    "https://aiplatform.googleapis.com/"
check_url "Google APIs"  "https://www.googleapis.com/"
check_url "OAuth tokens" "https://oauth2.googleapis.com/"
check_url "Hugging Face" "https://huggingface.co/"
check_url "Docker Hub"   "https://registry-1.docker.io/v2/"
if [ -n "${HTTPS_PROXY:-${https_proxy:-}}" ]; then
  warn "HTTPS proxy is set (${HTTPS_PROXY:-${https_proxy:-}}); Docker and Python will need it too"
fi

echo "-- Ports"
if command -v ss >/dev/null 2>&1; then
  for p in 5432 8501; do
    if ss -ltn "( sport = :$p )" | grep -q ":$p"; then warn "Port $p already in use"
    else ok "Port $p free"; fi
  done
else
  warn "'ss' not available; skipped port check for 5432 and 8501"
fi

echo
echo "== Summary: $PASS pass, $WARN warn, $FAIL fail =="
[ "$FAIL" -eq 0 ]
