-- Hosted demo: Snowflake's own compute limits, the hard backstop behind the app's
-- limits (usage.py: SQL time per question, per day and in total).
--
-- Makes a warehouse used only by the demo, with a daily credit cap, so the demo
-- never shares AGENT_WH (and its monthly cap) with your own use. Then set on the
-- server: SNOWFLAKE_WAREHOUSE=DEMO_WH.
--
-- Run in a Snowsight worksheet as ACCOUNTADMIN, after setup_agent_role.sql. If the
-- clinical account is configured, run it there too and set
-- CLINICAL_SNOWFLAKE_WAREHOUSE=DEMO_WH.
--
-- Raise a cap later, without redeploying:
--   ALTER RESOURCE MONITOR DEMO_DAILY_MONITOR SET CREDIT_QUOTA = 3;

USE ROLE ACCOUNTADMIN;

-- 1. The demo's warehouse: extra-small, one cluster, short timeouts.
CREATE WAREHOUSE IF NOT EXISTS DEMO_WH
  WAREHOUSE_SIZE = XSMALL
  AUTO_SUSPEND = 60                       -- stop paying 60 seconds after the last query
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE
  STATEMENT_TIMEOUT_IN_SECONDS = 60       -- the app's per-statement cap, enforced here too
  STATEMENT_QUEUED_TIMEOUT_IN_SECONDS = 30
  COMMENT = 'Compute for the hosted demo of the data agent';

GRANT USAGE ON WAREHOUSE DEMO_WH TO ROLE AGENT_RO;

-- 2. A daily credit cap: notify at 80%, stop the warehouse at 100%. The app then
--    refuses new questions for the rest of the UTC day (usage.note_snowflake_suspended).
CREATE RESOURCE MONITOR IF NOT EXISTS DEMO_DAILY_MONITOR
  WITH CREDIT_QUOTA = 2
  FREQUENCY = DAILY
  START_TIMESTAMP = IMMEDIATELY
  TRIGGERS ON 80 PERCENT DO NOTIFY
           ON 100 PERCENT DO SUSPEND_IMMEDIATE;

ALTER WAREHOUSE DEMO_WH SET RESOURCE_MONITOR = DEMO_DAILY_MONITOR;

-- 3. Optional, a monthly cap. A warehouse has one monitor, so a monthly cap on the
--    demo alone needs the daily cap above lowered to fit: 30 days x 2 credits = 60
--    credits a month at most. An account-level monitor would cap every warehouse
--    in the account, including your own work, so it is not used here.

-- Check: the warehouse and its monitor.
SHOW WAREHOUSES LIKE 'DEMO_WH';
SHOW RESOURCE MONITORS LIKE 'DEMO_DAILY_MONITOR';
