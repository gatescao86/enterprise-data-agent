# Deploy the hosted demo

One always-on VM runs the app, the Docker sandbox (under gVisor) and Caddy for
HTTPS. SQLite and the workspace live on the VM's persistent disk. Visitors sign
in with Google or GitHub. Each gets one question (by default), then can keep
exploring their chat and the demo projects. The demo uses your Anthropic and
Snowflake accounts, so the usage limits below are what protect them.

The commands assume Google Cloud. Any Ubuntu 24.04 VM works the same way; skip
the `gcloud` parts.

## 1. Accounts and keys

1. **Domain:** pick a hostname for the demo, e.g. `demo.example.com`.
2. **Anthropic:** in the Claude Console, create a workspace for the demo. Give it
   a monthly spend limit a little above `lifetime.cost_usd` (default $300), then
   create an API key in it.
3. **Snowflake:**
   - Run [`sql/setup_demo_limits.sql`](../sql/setup_demo_limits.sql) as
     ACCOUNTADMIN. It creates `DEMO_WH`, with a daily credit cap, for the demo
     only.
   - Make a key pair for the server's user, the same way as
     [self-host.md](self-host.md) step 1, and keep the private key for step 4.
4. **Google sign-in:**
   - In Google Cloud Console, go to APIs & Services, then Credentials, then
     Create OAuth client ID, and choose Web application.
   - Authorized redirect URI: `https://demo.example.com/auth/google/callback`.
   - On the consent screen, the scopes are `openid`, `email` and `profile`.
5. **GitHub sign-in:**
   - In GitHub, go to Settings, then Developer settings, then OAuth Apps, then
     New OAuth App.
   - Callback URL: `https://demo.example.com/auth/github/callback`.

## 2. The VM

```bash
gcloud compute addresses create ai-workspace-ip --region us-central1
gcloud compute instances create ai-workspace \
  --zone us-central1-a --machine-type e2-standard-2 \
  --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud \
  --boot-disk-size 30GB --address ai-workspace-ip \
  --tags http-server,https-server --scopes storage-rw
gcloud compute firewall-rules create allow-web --allow tcp:80,tcp:443 \
  --target-tags http-server,https-server
```

Point the domain's DNS A record at the address. Then add a weekly snapshot
schedule for the disk: Compute Engine, then Snapshots, then Snapshot schedules.

On the VM (`gcloud compute ssh ai-workspace`):

```bash
curl -fsSLO https://raw.githubusercontent.com/<you>/enterprise-data-agent/main/deploy/setup_vm.sh
sudo DOMAIN=demo.example.com REPO=https://github.com/<you>/enterprise-data-agent.git bash setup_vm.sh
```

## 3. Backups

```bash
gcloud storage buckets create gs://<bucket> --location us-central1
echo '{"rule":[{"action":{"type":"Delete"},"condition":{"age":30}}]}' > lifecycle.json
gcloud storage buckets update gs://<bucket> --lifecycle-file lifecycle.json
```

## 4. Settings and keys on the VM

Copy the Snowflake private key to `/etc/data-agent/keys/rsa_key.p8`, then:

```bash
sudo chown root:agent /etc/data-agent/keys/rsa_key.p8
sudo chmod 640 /etc/data-agent/keys/rsa_key.p8
```

Write `/etc/data-agent/env` (`sudo chmod 640`, `sudo chown root:agent`):

```bash
AUTH=on
PUBLIC_URL=https://demo.example.com
OWNER_EMAILS=you@example.com            # your sign-in email: unlimited, sees Usage
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
GITHUB_CLIENT_ID=...
GITHUB_CLIENT_SECRET=...
ANTHROPIC_API_KEY=...                   # the demo workspace's key
DATA_AGENT_MODEL=claude-sonnet-5-5
SNOWFLAKE_ACCOUNT=...
SNOWFLAKE_USER=...
SNOWFLAKE_ROLE=AGENT_RO
SNOWFLAKE_WAREHOUSE=DEMO_WH
SNOWFLAKE_DATABASE=SNOWFLAKE_PUBLIC_DATA_FREE
SNOWFLAKE_SCHEMA=PUBLIC_DATA_FREE
SNOWFLAKE_PRIVATE_KEY_PATH=/etc/data-agent/keys/rsa_key.p8
# Optional clinical account: the CLINICAL_SNOWFLAKE_* settings, else leave out.
WORKSPACE_DIR=/var/lib/data-agent
SANDBOX_RUNTIME=runsc
SCHEDULER=on
BACKUP_BUCKET=gs://<bucket>
```

To keep these in Secret Manager instead, store the file as a secret and fetch it
when you deploy:

```bash
gcloud secrets versions access latest --secret data-agent-env | sudo tee /etc/data-agent/env >/dev/null
```

## 5. Deploy

```bash
sudo -u agent /opt/data-agent/deploy/deploy.sh main    # or a tag
sudo systemctl restart data-agent
journalctl -u data-agent -f                            # logs
```

Open `https://demo.example.com` and sign in with an `OWNER_EMAILS` address.

- **Check the limits:** in the account menu (bottom of the sidebar), open
  **Usage and limits**.
- **Make demo projects:** run the workflows you want to show, then choose
  **Show as demo** in each project's menu.

## Operating it

- **Change a limit or pause questions:** use the Usage page, or the CLI on the
  VM. Changes apply from the next question, with no restart:

  ```bash
  sudo -u agent bash -c 'set -a; . /etc/data-agent/env; cd /opt/data-agent;
    ~/.local/bin/uv run --no-sync python -m data_agent.usage set live_execution 0'
  ```

- **Snowflake's cap:** `ALTER RESOURCE MONITOR DEMO_DAILY_MONITOR SET CREDIT_QUOTA = 3;`.
  When the monitor stops the warehouse, the app refuses new questions until the
  next UTC day.
- **Clean-up:** trial accounts unused for 30 days are deleted with their data.
  This runs once a day, with the scheduler.
- **Update:** run `deploy.sh <version>`, then restart the service.
