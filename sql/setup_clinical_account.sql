-- One-time setup in the SECOND Snowflake account (the one with clinical trial
-- data): a read-only role, a tiny warehouse and a service user that logs in
-- with a key pair (no password). Same idea as setup_agent_role.sql.
--
-- Before running:
--   1. Make a key pair on your machine (the private key never leaves it):
--        mkdir -p ~/.snowflake
--        openssl genrsa 2048 | openssl pkcs8 -topk8 -nocrypt -out ~/.snowflake/clinical_rsa_key.p8
--        openssl rsa -in ~/.snowflake/clinical_rsa_key.p8 -pubout -out ~/.snowflake/clinical_rsa_key.pub
--        chmod 600 ~/.snowflake/clinical_rsa_key.p8
--   2. Below, replace:
--        CLINICAL_DB / CLINICAL_SCHEMA  the database and schema with the trial data
--        <PUBLIC KEY>                   the contents of clinical_rsa_key.pub, without
--                                       the BEGIN/END lines, on one line
--
-- Then run it in a Snowsight worksheet in that account as ACCOUNTADMIN, and
-- fill in the CLINICAL_SNOWFLAKE_* settings in .env (see .env.example).

USE ROLE ACCOUNTADMIN;

-- 1. A role that can only read.
CREATE ROLE IF NOT EXISTS AGENT_RO
  COMMENT = 'Read-only role for the data agent';

-- 2. A dedicated, tiny warehouse, so the agent's spend is easy to see and cap.
CREATE WAREHOUSE IF NOT EXISTS AGENT_WH
  WAREHOUSE_SIZE = XSMALL
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE
  STATEMENT_TIMEOUT_IN_SECONDS = 120
  COMMENT = 'Compute for the data agent';

GRANT USAGE ON WAREHOUSE AGENT_WH TO ROLE AGENT_RO;

-- 3. Read access to the clinical trial data. Use ONE of the two blocks.

-- 3a. If CLINICAL_DB is a shared (Marketplace / data share) database:
GRANT IMPORTED PRIVILEGES ON DATABASE CLINICAL_DB TO ROLE AGENT_RO;

-- 3b. If CLINICAL_DB is an ordinary database in this account:
-- GRANT USAGE ON DATABASE CLINICAL_DB TO ROLE AGENT_RO;
-- GRANT USAGE ON SCHEMA CLINICAL_DB.CLINICAL_SCHEMA TO ROLE AGENT_RO;
-- GRANT SELECT ON ALL TABLES IN SCHEMA CLINICAL_DB.CLINICAL_SCHEMA TO ROLE AGENT_RO;
-- GRANT SELECT ON ALL VIEWS IN SCHEMA CLINICAL_DB.CLINICAL_SCHEMA TO ROLE AGENT_RO;
-- GRANT SELECT ON FUTURE TABLES IN SCHEMA CLINICAL_DB.CLINICAL_SCHEMA TO ROLE AGENT_RO;
-- GRANT SELECT ON FUTURE VIEWS IN SCHEMA CLINICAL_DB.CLINICAL_SCHEMA TO ROLE AGENT_RO;
--     and the Cortex Search service (a shared database's IMPORTED PRIVILEGES
--     already cover it):
-- GRANT USAGE ON CORTEX SEARCH SERVICE CLINICAL_DB.CLINICAL_SCHEMA.<SERVICE NAME> TO ROLE AGENT_RO;

-- 4. A service user for the agent: key-pair login only, no password, and
--    AGENT_RO as its only role.
CREATE USER IF NOT EXISTS DATA_AGENT
  TYPE = SERVICE
  DEFAULT_ROLE = AGENT_RO
  DEFAULT_WAREHOUSE = AGENT_WH
  RSA_PUBLIC_KEY = '<PUBLIC KEY>'
  COMMENT = 'The data agent (read-only)';

GRANT ROLE AGENT_RO TO USER DATA_AGENT;

-- 5. Spending cap: suspend the warehouse after 5 credits in a month.
CREATE RESOURCE MONITOR IF NOT EXISTS AGENT_MONITOR
  WITH CREDIT_QUOTA = 5
  FREQUENCY = MONTHLY
  START_TIMESTAMP = IMMEDIATELY
  TRIGGERS ON 80 PERCENT DO NOTIFY
           ON 100 PERCENT DO SUSPEND_IMMEDIATE;

ALTER WAREHOUSE AGENT_WH SET RESOURCE_MONITOR = AGENT_MONITOR;

-- Check: the account identifier for .env (e.g. ORGNAME-ACCOUNTNAME)...
SELECT CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME() AS account_for_env;
-- ...and that the role can read the data:
USE ROLE AGENT_RO;
USE WAREHOUSE AGENT_WH;
SHOW VIEWS IN SCHEMA CLINICAL_DB.CLINICAL_SCHEMA;
SHOW CORTEX SEARCH SERVICES IN SCHEMA CLINICAL_DB.CLINICAL_SCHEMA;
-- And who has the role (DATA_AGENT should be listed):
SHOW GRANTS OF ROLE AGENT_RO;
