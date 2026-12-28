-- One-time Snowflake setup: a locked-down role and warehouse for the agent.
-- Run this yourself in a Snowsight worksheet (as ACCOUNTADMIN), then set
--   SNOWFLAKE_ROLE=AGENT_RO
--   SNOWFLAKE_WAREHOUSE=AGENT_WH
-- in your .env.
--
-- Why: the agent will run SQL that an LLM writes. It should connect as a role
-- that can only READ the data it needs: never ACCOUNTADMIN, which can drop
-- databases, create users and spend money.

USE ROLE ACCOUNTADMIN;

-- 1. A role that can do almost nothing until we grant it something.
CREATE ROLE IF NOT EXISTS AGENT_RO
  COMMENT = 'Read-only role for the data agent';

-- 2. A dedicated, tiny warehouse (compute). Keeping it separate means the
--    agent's spend is easy to see and to cap.
CREATE WAREHOUSE IF NOT EXISTS AGENT_WH
  WAREHOUSE_SIZE = XSMALL
  AUTO_SUSPEND = 60            -- stop paying 60 seconds after the last query
  AUTO_RESUME = TRUE           -- wake up automatically when a query arrives
  INITIALLY_SUSPENDED = TRUE
  STATEMENT_TIMEOUT_IN_SECONDS = 120
  COMMENT = 'Compute for the data agent';

GRANT USAGE ON WAREHOUSE AGENT_WH TO ROLE AGENT_RO;

-- 3. Read access to the data. SNOWFLAKE_PUBLIC_DATA_FREE is a shared
--    (Marketplace) database, which is read-only by nature; for shared
--    databases you grant IMPORTED PRIVILEGES instead of SELECT per table.
GRANT IMPORTED PRIVILEGES ON DATABASE SNOWFLAKE_PUBLIC_DATA_FREE TO ROLE AGENT_RO;

-- 4. Let your user switch to the role.
GRANT ROLE AGENT_RO TO USER GATESCAO;

-- 5. Spending cap: suspend the warehouse after 5 credits in a month.
CREATE RESOURCE MONITOR IF NOT EXISTS AGENT_MONITOR
  WITH CREDIT_QUOTA = 5
  FREQUENCY = MONTHLY
  START_TIMESTAMP = IMMEDIATELY
  TRIGGERS ON 80 PERCENT DO NOTIFY
           ON 100 PERCENT DO SUSPEND_IMMEDIATE;

ALTER WAREHOUSE AGENT_WH SET RESOURCE_MONITOR = AGENT_MONITOR;

-- Check: this should succeed...
USE ROLE AGENT_RO;
USE WAREHOUSE AGENT_WH;
SELECT COUNT(*) FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.AIRCRAFT_CARRIER_INDEX;
-- ...and this should fail with "insufficient privileges":
-- CREATE DATABASE should_not_work;
