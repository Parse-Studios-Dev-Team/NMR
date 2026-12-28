# Month package for the outside accountant

The shop owner's agent can read a month, assemble the package, and queue it
for the CPA. NMR does not email anyone. There is no SMTP client, no mail
provider, and no network send in this path.

A human or an ops step delivers the queued row. Until that step exists,
`status` stays `queued` and `sent_at` stays empty. The application only
inserts `queued`. It never marks a row sent.

## Contact on file

Each account has at most one accountant contact: a name and an email. Tests
use a fake contact (`FAKE CPA`, `fake-cpa@example.com`). Putting the contact
on file does not send anything.

- `PUT /api/accounts/{account_id}/accountant-contact`
- `GET /api/accounts/{account_id}/accountant-contact`

## Package

`POST /api/export/month-package` with `{account_id, month}` builds
`nmr.month_package.v1`. MCP tool: `export_month_package`.

The package wraps the signed export (`signed_export`, schema `nmr.export.v1`,
same checksum and signature as `POST /api/export`). The accountant blocks sit
beside that snapshot. 1099 totals are summed from ledger rows for the year to
date. They are not copied out of the export.

Blocks:

- `income_by_category` — cleared unlinked inflows in the month, by category
- `expense_by_category` — signed net (`spent` minus `returned`) from
  `read_month_summary`. A category that is only inflow stays on the income side
- `bank_tie_out` — `books` from `available()` as of month-end. The statement
  boundary is `posted_on` (or `occurred_on` when `posted_on` is empty). A row
  authorized on or before month-end but posted after it stays in the next
  period, so the books can match the bank. An authorized-date cut pulls that
  row into the closed month and the books drift from the statement. The block
  also has the statement ending balance when that month-end statement is on
  file, and reconciliation `gap`. `ties` is true when the gap is 0.00 and
  books equal that ending balance
- `refunds_and_chargebacks` — category Refunds & Chargebacks: `spent`,
  `returned`, `net`, and the rows
- `owner_draws` — Owner Draw rows, including "Owner Draw / Personal", and the net total
- `uncategorized` — rows in the month that still have no category
- `candidates_1099` — payees paid at least 600.00 from January 1 through the
  month end who are filed as Contract Labor (1099) or paid by Zelle or check.
  Card processors, transfers, owner draws (including personal), payroll,
  sales tax, rent, and other operating categories are not 1099 candidates

## Follow-ups

`GET /api/accounts/{account_id}/cpa-followup?question_type=&period=`

MCP tool: `answer_cpa_followup(account_id, question_type, period)`.

`period` is `YYYY-MM`. `question_type` is one of:

- `1099_vendors` — the year-to-date candidates, total, and supporting rows
- `refunds_net` — spent, returned, net, and the rows for that month
- `owner_draws` — total and the rows for that month

## Outbox

`POST /api/export/month-package/send` (MCP: `send_package_to_accountant`)
requires the contact on file. It writes one `accountant_outbox` row:

| column | meaning |
| --- | --- |
| `status` | `queued` when NMR records it |
| `package` | the month package JSON |
| `recipient_name`, `recipient_email` | copied from the contact on file |
| `sent_at` | empty until a human or ops step delivers the row |

The response is `status: queued`, `emailed: false`, and a note that NMR does
not email. Calling it again queues another row. It does not send the first one.
