# Data flow: forecast what-if

`forecast_what_if` lives in `backend/app/domain/projection.py`. HTTP is
`POST /api/projection/what-if`. MCP tool `forecast_what_if` returns that body
unchanged. `voice_query` reads the same forecast when the caller passes
`what_if` items, and speaks `answer`.

## Where the data comes from

Balances come from `projected()` (and `available()` for days before today),
the same functions as the rest of NMR. Saved schedules are expanded in memory
through the horizon, including dates past the 31-day materialization window.
The caller also sends hypothetical items: a signed amount, a start date, a
cadence (`once`, `weekly`, `every_2_weeks`, or `monthly`), and an optional
payee. The horizon is at most 365 days ahead and cannot be before today.

## What is written

The forecast is computed in memory. Ledger rows, scheduled templates,
statements, and audit rows stay as they were. `voice_query` is the same: it
reads the forecast and leaves those tables unchanged.

## What goes to the AI

The body has `account_id`, `horizon_date`, `baseline_projected`,
`what_if_projected`, `low_point` (a date and a projected balance), and
`answer`. The app fields keep exact cents so the books stay checkable.

`answer` is the spoken text the AI receives from `forecast_what_if` and from
`voice_query`. It is at most two sentences, and `_what_if_answer` drops
anything past the second sentence. Dollars in that text are ranges, such as a
baseline of $5,000–10,000 and a what-if of $1,000–5,000. Payee names are not
in it. Exact cents stay on `baseline_projected`, `what_if_projected`, and
`low_point.projected` for the app. The number of hypothetical items is a
count range, such as a handful of items. This path has no score. If one is
added later it is low, med, or high.
