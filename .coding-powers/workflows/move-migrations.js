// Move the SQL migrations out of the docs tree into a conventional location, with no change to what
// has been applied. File names and contents stay byte-identical, so schema_migrations is untouched.
const task = `
OBJECTIVE
Move the migration SQL from docs/design/sql/ to backend/migrations/, update the one path constant and the living documentation, and prove that the database still reports itself up to date with no hash mismatch. This is a relocation, not a rewrite.

REPO
/Users/rohithsai/.superset/worktrees/ai-video-cleaner/translucent-science-a8d82136, branch greeting-stepwise-check-i-a8d82136.

WHY (decided by the owner)
Migrations belong in a dedicated migration directory next to the code that applies them, which is the convention every mainstream tool follows (Flyway keeps them under db/migration, Alembic under migrations/, Rails under db/migrate). Keeping executable schema under docs/ was a deliberate early choice, and the owner is now overruling it. The schema design prose stays in docs/design/.

MECHANICS ALREADY VERIFIED (do not re-derive)
- backend/scripts/migrate.py has SQL_DIR = BACKEND.parent / "docs" / "design" / "sql" and applies every NN_*.sql except *_tests.sql in name order, recording filename + sha256 in migrations.schema_migrations.
- backend/scripts/check_db.py imports SQL_DIR from migrate.py and runs SQL_DIR / "03_rls_tests.sql", so the move carries it automatically.
- .github/workflows/ci.yml only calls scripts/migrate.py and scripts/check_db.py; it embeds no path.
- migrations.schema_migrations keys on FILENAME only, so relocating the files with identical names re-applies nothing.
- 14 of the 15 files are applied (14_runs_intent.sql and 15_runs_summary.sql included). Never edit the contents of an applied file: migrate.py exits with a sha256 mismatch.

WHAT TO DO
1. git mv docs/design/sql backend/migrations (keep every filename and every byte of every .sql file unchanged; do not reformat or reorder them).
2. In backend/scripts/migrate.py set SQL_DIR to BACKEND / "migrations" and update the module docstring and any other path mention. Leave the applied-state logic, the regex, the hash check and the CLI untouched.
3. Update every LIVING reference to the old path:
   - CLAUDE.md
   - README.md (the repository layout table row)
   - docs/plan/phases.md
   - .coding-powers/specs/phase1.md
   - backend/app/contracts/enums.py (docstring)
   - docs/design/hld-lld.md, if it mentions the path
4. Historical documents stay as they are: docs/plan/post-upload/*, docs/plan/real-inputs-lanes/*, docs/plan/real-inputs-and-simplification.md, docs/research/findings-2026-10-17.md. They record past work and rewriting them is churn. Instead, add one short line to docs/plan/phases.md: migrations now live in backend/migrations/; older plan documents may still cite docs/design/sql/.
5. Add the immutability rule where a reader will find it, in CLAUDE.md next to the new-tables rule, one bullet: an applied migration file is frozen (migrate.py records its sha256), so a correction is a new numbered file, never an edit.
6. Leave a one-paragraph README.md inside backend/migrations/ that says: forward-only ordered NN_*.sql, applied by backend/scripts/migrate.py, recorded in migrations.schema_migrations, never edited once applied, tests file 03_rls_tests.sql runs via backend/scripts/check_db.py. Keep it short.

INVARIANT
- No SQL file content changes. Verify with git diff --stat on the moved files before and after: they must be pure renames.
- migrations.schema_migrations is not touched by hand and needs no migration.
- No change to backend/app behaviour, to the test suite, or to CI.
- Do not run a repo-wide formatter.

CHECK
cd backend && uv run python scripts/migrate.py            # must print an up-to-date style message, no sha256 mismatch
cd backend && uv run python scripts/check_db.py           # RLS + integrity tests still pass from the new location
cd backend && uv run pytest -q
cd backend && uv run ruff check app tests scripts && uv run pyright && uv run python scripts/check_layout.py
git status --porcelain docs/design/sql backend/migrations  # must show renames only, no content edits
grep -rn "docs/design/sql" --include=*.py --include=*.yml --include=*.md --include=*.toml . | grep -v node_modules | grep -v "docs/plan/post-upload" | grep -v "docs/plan/real-inputs" | grep -v "docs/research"   # must be empty
Report every command's result.

TESTS
- No new tests are needed for the move itself; the evidence is that migrate.py reports up to date and check_db.py passes from the new location. Say so explicitly in the receipt rather than inventing a test.

STOP
Stop after those commands pass. Return an evidence receipt: what moved, the path constant change, the docs updated, the leftover-reference grep result, the migrate/check_db output, and anything you deliberately did not change.
`;

const out = await runs.run("migrations-move", {
  agent: "worker",
  model: "ollama-cloud/glm-5.3",
  thinking: "high",
  timeoutMs: 1200000,
  task,
});

return { worker: out };
