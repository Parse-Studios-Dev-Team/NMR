# Remove one ledger import batch

Use this after a backup when an `import_key` was booked twice (example: Checking `v1-migrate` plus `demo-checking-2024-01-to-2024-12`).

This is an **operator tool**. It talks to `POST /api/ledger/import-batch/remove` (same cascade as `delete_transaction`: splits, embeddings, dismissed pairs, linked counterparts, debt reversal). It does **not** delete statements. CI must never run `--confirm` against a household database.

## Backup first

Read [database-and-backups.md](./database-and-backups.md). Take a fresh dump before any confirm. Default Compose does not start a backup sidecar, so dump Postgres yourself if that sidecar is not running:

```bash
docker compose exec postgres pg_dump -U postgres -Fc nmr_v2 > backups/pre-remove-import-batch.dump
```

Keep that dump until the ledger looks right. Restore is `scripts/restore-nmr.sh` if you need to undo a sealed backup, or `pg_restore` from the dump above.

## Dry-run (prints counts, deletes nothing)

HTTP / MCP / script all default to dry-run unless `confirm: true`.

```bash
export NMR_API_BASE_URL=http://localhost:8010
export NMR_AGENT_SECRET=...

python scripts/remove-import-batch.py \
  --account-id 102 \
  --import-key demo-checking-2024-01-to-2024-12 \
  --occurred-on-to 2024-08-31
```

Or MCP `remove_import_batch` with the same fields and **no** `confirm`. Expect `entries`, `splits`, `linked_counterparts`, and a date range. `statements_untouched` must stay true.

## Confirm delete

Only after the dry-run counts look right:

```bash
REMOVE_IMPORT_BATCH_CONFIRM=1 python scripts/remove-import-batch.py \
  --account-id 102 \
  --import-key demo-checking-2024-01-to-2024-12 \
  --occurred-on-to 2024-08-31 \
  --confirm
```

MCP: same payload plus `confirm: true` after the human says yes.

If the dry-run lists a linked counterpart account this login is not granted, do not confirm under that login. The confirm will be refused and will delete nothing, including the unlinked rows in the batch. Run the confirm as a user granted every counterpart account in the dry-run, after the backup.

## Operator checklist (example books)

Owner lock in this example: **keep** `v1-migrate`, **drop** `demo-checking-2024-01-to-2024-12`.

1. Backup (`docs/ops/database-and-backups.md`).
2. Dry-run the script/MCP for Checking `account_id = 102`, import_key `demo-checking-2024-01-to-2024-12`, `occurred_on_to = 2024-08-31`. The overlap includes July and earlier back through that key’s range — not August-only.
3. Confirm the dry-run does **not** include later per-day `demo-checking-*` keys. Do not mass-delete Savings (101) or Business (103).
4. Confirm `statements_untouched` — do not touch the statement anchor for that period end.
5. Run `--confirm` / `confirm: true` once.
6. Afterward the operator (not CI) re-runs imported-month closes through the overlap and fixes leftover pairs the dry-run listed. Live account ids and import keys belong in gitignored `mcp-server/accountant/HOUSEHOLD.local.md`, not in this doc.
