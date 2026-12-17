#!/usr/bin/env bash
# Artha Centralized Brain - one-time setup on the pilot VM (Ubuntu 24.04).
# Installs Docker Engine + Compose plugin from Docker's official apt repository,
# adds a 2 GB swap file as a safety net, and prepares /opt/artha-brain.
#
# Usage on the VM:  sudo bash ~/vm_bootstrap.sh

set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then echo "Run with sudo"; exit 1; fi
TARGET_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"

echo "== Packages"
apt-get update -y
apt-get install -y ca-certificates curl git python3-venv jq

echo "== Docker (official repository)"
if ! command -v docker >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
usermod -aG docker "$TARGET_USER"

echo "== Swap (2 GB safety net)"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "== Project directory"
install -d -o "$TARGET_USER" -g "$TARGET_USER" /opt/artha-brain

echo
echo "Done. Log out and back in so '$TARGET_USER' can use docker without sudo, then:"
echo "  cd /opt/artha-brain && git clone git@github.com:saptabayu23/artha-brain.git ."
echo "  (private repo: add a read-only deploy key first, see README 'Pilot VM on GCP')"
echo "  bash scripts/check_server.sh"
