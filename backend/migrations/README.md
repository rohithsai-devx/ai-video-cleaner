# Migrations

Forward-only ordered SQL migrations: every `NN_*.sql` (except `*_tests.sql`) is applied in name order by `backend/scripts/migrate.py`, which records each filename and sha256 in `migrations.schema_migrations`. Once a file is applied it is never edited — `migrate.py` fails on a sha256 mismatch, so a correction is a new numbered file. The tests file `03_rls_tests.sql` is not a migration: it runs via `backend/scripts/check_db.py` (CI).
