# Processing flag

A hand-entered row that is already pending at the bank can sit under **Processing**. Past due stays the list for a planned bill that never happened. An imported row with a real `import_key` is still Processing without this flag.

## Stored

`ledger_entries.processing_flag` is a boolean. The API, MCP, and ledger form call it `processing`. The migration adds the column with default `false`, so a row that already exists stays unflagged and keeps its current list.

## Set

`POST /api/ledger` and `PATCH /api/ledger/{id}` take `processing`. An agent user can set it; the field is not limited to a human session. MCP `add_transactions` accepts it on each entry, and `update_transaction` accepts it on the patch. The ledger form checkbox "Pending at the bank" sends it on create and on edit. `source` and `import_key` are still not editable on an existing row.

## Read

`is_processing_row` is true when the row is planned, has no `posted_on`, and either `processing` is true or the row is a non-`v1-` import. The projection `processing` list is what Home shows under Processing. Anything else planned and dated before today is Past due. The ledger chip and the Processing filter use the same rule. A false flag does not take an import-key row off Processing.

Unposted outflows still count. A credit with `processing` true counts in available at any age. A fresh imported Processing credit still counts when the flag is off. An older import with the flag off stays out until it posts. The stale flag is display-only.

## Cleared

A cleared status or a non-null `posted_on` stores `processing` false, including when the same request also sends `true`. A patch can set `processing` false while the row stays planned. That puts a past hand-entered row back on Past due. Promoting an in-flight import to cleared also stores false.
