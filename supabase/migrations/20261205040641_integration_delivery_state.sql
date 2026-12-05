-- Private delivery metadata only. No message bodies or provider credentials.
CREATE TABLE folio.whatsapp_windows (
    phone TEXT PRIMARY KEY,
    last_received DOUBLE PRECISION NOT NULL
);
CREATE TABLE folio.whatsapp_deliveries (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    phone TEXT NOT NULL,
    provider_id TEXT UNIQUE,
    status TEXT NOT NULL,
    created TEXT NOT NULL,
    updated TEXT NOT NULL
);
CREATE INDEX whatsapp_deliveries_user ON folio.whatsapp_deliveries(user_id,created);
ALTER TABLE folio.whatsapp_windows ENABLE ROW LEVEL SECURITY;
ALTER TABLE folio.whatsapp_deliveries ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.whatsapp_windows,folio.whatsapp_deliveries FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.whatsapp_windows,folio.whatsapp_deliveries TO folio_app;
CREATE POLICY backend_access ON folio.whatsapp_windows FOR ALL TO folio_app USING(true) WITH CHECK(true);
CREATE POLICY backend_access ON folio.whatsapp_deliveries FOR ALL TO folio_app USING(true) WITH CHECK(true);
