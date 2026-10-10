# Approved local solution implementation
1. P0: durable v2 ingestion store, atomic page progress, manifest/schema validation, additive legacy import; tests: rollback, restart, scope isolation, idempotence, same-day history, status propagation.
2. P1: shared public listing/rent parser and persistent local browser runner, exclusive profile lock, human pause/resume, current-page HTML import; tests: varied markup, captcha/login/empty/unknown, range rents, session lifecycle.
3. P2: read-only research quality/changes/comparable rent gates; canonical city/metric definitions and financial ann_date versions; test explicit insufficient samples, no partial disappearances, as-of dates.
4. P3: parameterized read-only MCP queries, stable pagination and count-checked safe CSV/JSONL bulk exports; integration tests through stdio.
5. Fresh review, fix important findings; deploy changed files only with source-hash precondition, SQLite Backup API, initialize additive tables/import existing observations; register local Codex MCP without changing other services.
6. Bounded live trial and saved stability metrics. 3-day/7-session evidence stays pending until observed; no claim of unattended stability or invented transaction labels.
