#!/usr/bin/env bash
# Nightly backup (data-agent-backup.timer): a consistent copy of the SQLite
# database and a tar of the workspace, uploaded to BACKUP_BUCKET (gs://...).
# Give the bucket a 30-day delete rule (docs/deploy.md).
set -euo pipefail
: "${WORKSPACE_DIR:?}" "${BACKUP_BUCKET:?}"
stamp="$(date -u +%Y-%m-%dT%H%M%SZ)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

sqlite3 "$WORKSPACE_DIR/conversations.sqlite" ".backup '$tmp/conversations.sqlite'"
tar -czf "$tmp/workspace.tar.gz" -C "$WORKSPACE_DIR" --exclude=conversations.sqlite* .
gcloud storage cp "$tmp/conversations.sqlite" "$tmp/workspace.tar.gz" "$BACKUP_BUCKET/$stamp/"
echo "Backed up to $BACKUP_BUCKET/$stamp/"
