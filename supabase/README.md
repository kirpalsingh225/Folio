# Database migrations

Keep all PostgreSQL schema changes in `supabase/migrations/<timestamp>_<name>.sql`.
Create the file before applying the change to Supabase, including table, index,
constraint, grant and RLS policy changes. Never edit an already-applied migration;
create a new forward migration for corrections.

From the repository root, create a migration with:

```powershell
npx --yes supabase@3.5.0 migration new descriptive_change_name
```

Write and review the SQL, validate it against an isolated database, then apply that
same SQL through the administrator migration connection or Supabase migration
tool. Keep the file in version control with its application changes. The running
application must not apply PostgreSQL DDL.

## Existing project baseline

The existing schema baseline files were moved here unchanged. Their filenames use the
verified versions already recorded in the hosted project's migration history;
they must not be reapplied there.

These files are a schema baseline, not a complete mirror of hosted migration
history. Historical backend-login provisioning and temporary validation-schema
creation/removal are not included. For a fresh database, apply the base schema,
provision the restricted `folio_app` backend role and its grants/RLS policies as
described in [setup](../docs/SETUP.md), then apply the Google Auth and integration migrations in timestamp order. Keep role
passwords outside migration files.

Do not run a blind migration push/reset or rewrite hosted migration history to
reconcile this baseline. Reconcile the target history explicitly before adopting
CLI deployment for an existing project.

Never put credentials, user records or database exports in this folder. The
SQLite data-transfer helper is separate: its sensitive snapshots and exports
remain ignored under `.data/migration/`.
