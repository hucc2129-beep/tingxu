#!/usr/bin/env bash
# Run on the user's Ubuntu ECS, not on the development computer.
set -euo pipefail
if [ "$(id -u)" -ne 0 ]; then
  echo 'Run: sudo bash deploy/setup-ubuntu.sh'
  exit 1
fi
. /etc/os-release
if [ "${ID:-}" != ubuntu ]; then
  echo 'This installer supports Ubuntu only.'
  exit 1
fi
apt-get update
apt-get install -y ca-certificates curl unzip docker.io docker-compose-v2
systemctl enable --now docker
docker version --format '{{.Server.Version}}'
docker compose version
echo 'Docker is ready. Next run: sudo docker compose -f compose.ip.yaml up -d --build'
