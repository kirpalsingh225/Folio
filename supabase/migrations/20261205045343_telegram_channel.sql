-- Telegram replaces the retired WhatsApp runtime. Historical tables/data are preserved.
SET search_path TO folio,pg_catalog;

CREATE TABLE IF NOT EXISTS telegram_links(chat_id TEXT PRIMARY KEY,user_id TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1,briefing INTEGER NOT NULL DEFAULT 0,
    next_briefing DOUBLE PRECISION NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS telegram_pairings(id TEXT PRIMARY KEY,user_id TEXT UNIQUE NOT NULL,
    token_hash TEXT UNIQUE NOT NULL,expires DOUBLE PRECISION NOT NULL,status TEXT NOT NULL,chat_id TEXT);
CREATE TABLE IF NOT EXISTS telegram_inbox(id BIGINT PRIMARY KEY,chat_id TEXT NOT NULL,user_id TEXT,
    text TEXT NOT NULL,status TEXT NOT NULL,created TEXT NOT NULL,display_name TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS telegram_inbox_pending ON telegram_inbox(status,id);
CREATE TABLE IF NOT EXISTS telegram_deliveries(id TEXT PRIMARY KEY,user_id TEXT,chat_id TEXT NOT NULL,
    message_id TEXT,status TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS telegram_deliveries_user ON telegram_deliveries(user_id,created);
CREATE TABLE IF NOT EXISTS telegram_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);

ALTER TABLE folio.telegram_links ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.telegram_links FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.telegram_links TO folio_app;
CREATE POLICY backend_access ON folio.telegram_links FOR ALL TO folio_app USING(true) WITH CHECK(true);

ALTER TABLE folio.telegram_pairings ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.telegram_pairings FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.telegram_pairings TO folio_app;
CREATE POLICY backend_access ON folio.telegram_pairings FOR ALL TO folio_app USING(true) WITH CHECK(true);

ALTER TABLE folio.telegram_inbox ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.telegram_inbox FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.telegram_inbox TO folio_app;
CREATE POLICY backend_access ON folio.telegram_inbox FOR ALL TO folio_app USING(true) WITH CHECK(true);

ALTER TABLE folio.telegram_deliveries ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.telegram_deliveries FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.telegram_deliveries TO folio_app;
CREATE POLICY backend_access ON folio.telegram_deliveries FOR ALL TO folio_app USING(true) WITH CHECK(true);

ALTER TABLE folio.telegram_state ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.telegram_state FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.telegram_state TO folio_app;
CREATE POLICY backend_access ON folio.telegram_state FOR ALL TO folio_app USING(true) WITH CHECK(true);
