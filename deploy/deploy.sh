#!/usr/bin/env bash
# Deploy a version on the VM, as the agent user:
#   sudo -u agent /opt/data-agent/deploy/deploy.sh v1.2.0   (a tag, a branch or a commit)
# Then: sudo systemctl restart data-agent
set -euo pipefail
version="${1:?give a tag, branch or commit}"
cd /opt/data-agent

git fetch --tags origin
git checkout --detach "$version"
"$HOME/.local/bin/uv" sync --frozen --no-dev
(cd web && npm ci && npm run build)
docker build -t data-agent-sandbox sandbox/

echo "Deployed $(git rev-parse --short HEAD). Restart: sudo systemctl restart data-agent"
