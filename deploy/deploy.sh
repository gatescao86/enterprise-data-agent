#!/usr/bin/env bash
# Deploy a version on the VM, as the agent user:
#   sudo -u agent /opt/data-agent/deploy/deploy.sh v1.2.0   (a tag, a branch or a commit)
# A branch name deploys origin's latest commit of it, not the VM's local branch.
# Then: sudo systemctl restart data-agent
set -euo pipefail
version="${1:?give a tag, branch or commit}"
cd /opt/data-agent

git fetch --prune --tags origin
if git rev-parse --verify --quiet "refs/remotes/origin/$version" >/dev/null; then
  target="refs/remotes/origin/$version"
else
  target="$version"
fi
commit=$(git rev-parse --verify --quiet "$target^{commit}") || {
  echo "Unknown tag, branch or commit: $version" >&2
  exit 1
}
git checkout --detach "$commit"
"$HOME/.local/bin/uv" sync --frozen --no-dev
(cd web && npm ci && npm run build)
docker build -t data-agent-sandbox sandbox/

echo "Deployed $(git rev-parse --short HEAD). Restart: sudo systemctl restart data-agent"
