# Data flow: client account and bank feed

`create_client_account` lives in `backend/app/domain/client_accounts.py`.
`import_bank_feed` lives in `backend/app/domain/bank_feed.py`. MCP calls the
same functions through HTTP. Neither path calls a bank.

## Where the data comes from

The person setting up the account sends a name and a type (`checking`,
`savings`, or `cash`). An opening balance and an opening date are optional
and must be sent together. A second call with the same name for that user
reads the account that is already there.

The bank feed is a file the owner already has. The format is `csv` or
`plaid_json`. A Plaid positive amount is money out and is stored as a
negative NMR amount. Dates come from the file's date columns, not from the
payee text.

## What is written

A new account inserts one `accounts` row and a grant for that user. When an
opening balance is included, one opening statement is recorded (`import_key`
`opening`). Finding an existing name writes nothing.

A feed writes ledger rows through `import_batch`, 100 rows at a time, on the
granted account. Cleared rows are the default. A pending Plaid row stays
planned, and a removed pending id can drop that planned row. A row that
already matches the account on posted or occurred date, amount, and
normalized payee is not inserted again. Replaying the same `import_key` and
`client_id` stays idempotent.

## What goes to the AI

`create_client_account` returns the account id, name, type, `active`, whether
this call created it, and the opening balance and date when a statement was
recorded.

`import_bank_feed` returns `created`, `skipped`, `errors`, `matched_existing`,
and short error details for rows that did not parse.

Dollar examples in this note are ranges, such as an opening balance of
$1,000–5,000. Feed size is a count range, such as tens of rows. This path has
no score. If one is added later it is low, med, or high.
