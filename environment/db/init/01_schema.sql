-- Container init entrypoint.
-- The postgres image runs every file in the init directory once,
-- in name order, when the data volume is first created.  Keep
-- this file a thin wrapper: real DDL lives in migrations so the
-- same scripts can run against an existing database.

\i /migrations/001_core_tables.sql
\i /migrations/002_indexes.sql
