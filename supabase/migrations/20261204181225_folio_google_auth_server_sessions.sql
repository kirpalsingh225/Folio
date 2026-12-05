-- Private BFF state only; identities themselves are managed through Supabase Auth APIs.
CREATE TABLE IF NOT EXISTS folio.auth_flows(
    token TEXT PRIMARY KEY,
    verifier TEXT NOT NULL,
    expires DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS folio.auth_identities(
    user_id TEXT PRIMARY KEY REFERENCES folio.users(id) ON DELETE CASCADE,
    auth_id TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS folio.auth_sessions(
    token TEXT PRIMARY KEY REFERENCES folio.sessions(token) ON DELETE CASCADE,
    auth_id TEXT NOT NULL,
    access_token TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    expires DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_flows_expiry ON folio.auth_flows(expires);
ALTER TABLE folio.auth_flows ENABLE ROW LEVEL SECURITY;
ALTER TABLE folio.auth_identities ENABLE ROW LEVEL SECURITY;
ALTER TABLE folio.auth_sessions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON folio.auth_flows,folio.auth_identities,folio.auth_sessions FROM PUBLIC,anon,authenticated;
GRANT SELECT,INSERT,UPDATE,DELETE ON folio.auth_flows,folio.auth_identities,folio.auth_sessions TO folio_app;
CREATE POLICY backend_access ON folio.auth_flows FOR ALL TO folio_app USING(true) WITH CHECK(true);
CREATE POLICY backend_access ON folio.auth_identities FOR ALL TO folio_app USING(true) WITH CHECK(true);
CREATE POLICY backend_access ON folio.auth_sessions FOR ALL TO folio_app USING(true) WITH CHECK(true);
