#!/usr/bin/env bash
# One-time setup of an Ubuntu 24.04 VM for the hosted demo. Run as root:
#   sudo DOMAIN=demo.example.com REPO=https://github.com/<you>/enterprise-data-agent.git bash setup_vm.sh
#
# Installs Docker with gVisor (the sandbox's runtime), uv, Node, Caddy and sqlite3;
# creates the `agent` user, /opt/data-agent (the code), /var/lib/data-agent (the
# data, on the persistent disk) and /etc/data-agent (settings and keys); installs
# the systemd units and the Caddyfile. Then follow docs/deploy.md.
set -euo pipefail
: "${DOMAIN:?set DOMAIN}" "${REPO:?set REPO}"

apt-get update
apt-get install -y ca-certificates curl gnupg git sqlite3 debian-keyring debian-archive-keyring apt-transport-https

# Docker (Ubuntu's package) and gVisor's runsc, registered as a Docker runtime.
apt-get install -y docker.io
curl -fsSL https://gvisor.dev/archive.key | gpg --dearmor -o /usr/share/keyrings/gvisor-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/gvisor-archive-keyring.gpg] https://storage.googleapis.com/gvisor/releases release main" \
  > /etc/apt/sources.list.d/gvisor.list
apt-get update && apt-get install -y runsc
runsc install
systemctl restart docker

# Node 22 (to build the web app).
curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
apt-get install -y nodejs

# Caddy (HTTPS with automatic certificates).
curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
apt-get update && apt-get install -y caddy

# The app's user. In the docker group to start sandbox containers: that is
# root-equivalent, so only the app's own code runs as this user.
id agent >/dev/null 2>&1 || useradd --create-home --shell /bin/bash agent
usermod -aG docker agent
sudo -u agent bash -c 'curl -LsSf https://astral.sh/uv/install.sh | sh'

install -d -o agent -g agent /opt/data-agent /var/lib/data-agent
install -d -m 750 -o root -g agent /etc/data-agent /etc/data-agent/keys
[ -d /opt/data-agent/.git ] || sudo -u agent git clone "$REPO" /opt/data-agent

cd /opt/data-agent/deploy
install -m 644 data-agent.service data-agent-backup.service data-agent-backup.timer /etc/systemd/system/
sed "s/{\$DOMAIN}/$DOMAIN/" Caddyfile > /etc/caddy/Caddyfile
systemctl daemon-reload
systemctl enable data-agent data-agent-backup.timer
systemctl reload caddy

echo "Next: write /etc/data-agent/env and the keys (docs/deploy.md), then run deploy/deploy.sh as agent."
