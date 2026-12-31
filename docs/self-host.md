# Self-host with your own keys

The hosted demo runs on the maintainer's Anthropic and Snowflake accounts, with
strict limits, and does not accept other keys. To use your own Anthropic API key
and Snowflake account, run the app yourself. It runs with no sign-in and no
limits (`AUTH=off`, the default).

## What you need

- Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 20+, and Docker
  (or OrbStack on a Mac) for the Python sandbox.
- An Anthropic API key, from the Claude Console.
- A Snowflake account with the free **Snowflake Public Data** Marketplace
  listing installed as the database `SNOWFLAKE_PUBLIC_DATA_FREE`.
- Optional: a second Snowflake account with the clinical trial and PubMed
  databases (`CLINICAL_TRIALS_RESEARCH_DATABASE`,
  `PUBMED_BIOMEDICAL_RESEARCH_CORPUS`). Without it, the Clinical Trials and
  Biomedical Literature data sources and their search tools are hidden.

## 1. Snowflake: a read-only role and a key pair

The agent runs model-written SQL, so it must connect with a read-only role.

1. Make a key pair. The private key stays on your machine:

   ```bash
   mkdir -p ~/.snowflake
   openssl genrsa 2048 | openssl pkcs8 -topk8 -nocrypt -out ~/.snowflake/rsa_key.p8
   openssl rsa -in ~/.snowflake/rsa_key.p8 -pubout -out ~/.snowflake/rsa_key.pub
   chmod 600 ~/.snowflake/rsa_key.p8
   ```

2. In a Snowsight worksheet, as ACCOUNTADMIN, run
   [`sql/setup_agent_role.sql`](../sql/setup_agent_role.sql). First replace
   `GATESCAO` with your user name. The script makes the `AGENT_RO` role, the
   `AGENT_WH` extra-small warehouse and a monthly credit cap.
3. Add the public key to your user:
   `ALTER USER <you> SET RSA_PUBLIC_KEY = '<rsa_key.pub without the BEGIN/END lines>';`
4. Optional clinical account: run
   [`sql/setup_clinical_account.sql`](../sql/setup_clinical_account.sql) there.
   Its comments explain each step.

## 2. Settings

```bash
cp .env.example .env
```

Fill in `.env`:

- `ANTHROPIC_API_KEY`
- the `SNOWFLAKE_*` settings, with `SNOWFLAKE_PRIVATE_KEY_PATH=~/.snowflake/rsa_key.p8`
- optionally, the `CLINICAL_SNOWFLAKE_*` settings

Leave the clinical settings blank to run without that account. `.env` is
git-ignored. Don't commit it.

## 3. Run

```bash
uv sync
docker build -t data-agent-sandbox sandbox/
cd web && npm ci && npm run build && cd ..
uv run python -m data_agent.server
```

Then open http://127.0.0.1:8000. The server binds to your machine only: in
this mode it has no sign-in, so don't expose it to a network.

For development, run Vite as well (`cd web && npm run dev`) and open
http://localhost:5173.
