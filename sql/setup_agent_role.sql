-- One-time Snowflake setup: a read-only role and a dedicated warehouse for the agent.
-- Run in a Snowsight worksheet as ACCOUNTADMIN, then set in .env:
--   SNOWFLAKE_ROLE=AGENT_RO
--   SNOWFLAKE_WAREHOUSE=AGENT_WH
--
-- Security: the agent runs model-written SQL and must connect with read-only
-- privileges (not ACCOUNTADMIN).

USE ROLE ACCOUNTADMIN;

-- 1. The role.
CREATE ROLE IF NOT EXISTS AGENT_RO
  COMMENT = 'Read-only role for the data agent';

-- 2. An extra-small warehouse dedicated to the agent (separate spend tracking and cap).
CREATE WAREHOUSE IF NOT EXISTS AGENT_WH
  WAREHOUSE_SIZE = XSMALL
  AUTO_SUSPEND = 60            -- stop paying 60 seconds after the last query
  AUTO_RESUME = TRUE           -- wake up automatically when a query arrives
  INITIALLY_SUSPENDED = TRUE
  STATEMENT_TIMEOUT_IN_SECONDS = 120
  COMMENT = 'Compute for the data agent';

GRANT USAGE ON WAREHOUSE AGENT_WH TO ROLE AGENT_RO;

-- 3. Read access. SNOWFLAKE_PUBLIC_DATA_FREE is a shared (Marketplace)
--    database: access is granted with IMPORTED PRIVILEGES.
GRANT IMPORTED PRIVILEGES ON DATABASE SNOWFLAKE_PUBLIC_DATA_FREE TO ROLE AGENT_RO;

-- 4. Grant the role to the current user.
GRANT ROLE AGENT_RO TO USER GATESCAO;

-- 5. Spending cap: suspend the warehouse after 5 credits in a month.
CREATE RESOURCE MONITOR IF NOT EXISTS AGENT_MONITOR
  WITH CREDIT_QUOTA = 5
  FREQUENCY = MONTHLY
  START_TIMESTAMP = IMMEDIATELY
  TRIGGERS ON 80 PERCENT DO NOTIFY
           ON 100 PERCENT DO SUSPEND_IMMEDIATE;

ALTER WAREHOUSE AGENT_WH SET RESOURCE_MONITOR = AGENT_MONITOR;

-- Check: this succeeds...
USE ROLE AGENT_RO;
USE WAREHOUSE AGENT_WH;
SELECT COUNT(*) FROM SNOWFLAKE_PUBLIC_DATA_FREE.PUBLIC_DATA_FREE.AIRCRAFT_CARRIER_INDEX;
-- ...and this fails with "insufficient privileges":
-- CREATE DATABASE should_not_work;
