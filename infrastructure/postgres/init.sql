-- Executed once when the Postgres volume is first created.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
-- Separate database for the automated test-suite so tests never touch dev data.
CREATE DATABASE documind_test OWNER documind;
\connect documind_test
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
