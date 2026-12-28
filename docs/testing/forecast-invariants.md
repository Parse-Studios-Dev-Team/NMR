# Forecast invariants (lab smoke + gate)

One script, two places: `scripts/forecast_smoke.py` runs every morning
against the live lab backend (read-only), and the staging gate runs the same
checks on demo data (`docs/ops/staging-gate.md`). If a check fails in one,
it fails in the other.

## The checks

| Check | Holds when |
|-------|-----------|
| `available_formula` | `available(today)` = statement ending balance + cleared rows whose post date (`posted_on`, or `occurred_on` when that is empty) is after `period_end` through today + unposted rows that count today (planned outflows dated on or before today; a credit with `processing` true at any age, or a fresh imported Processing credit within `STALE_PROCESSING_DAYS`). A debit already posted counts even when `occurred_on` is later. Also `points[today]` = `available` + today's rows only the forecast counts (a credit that is not processing, or a planned row whose `posted_on` is later). |
| `daily_points_match_rows` | For each day after today, the change in the daily projection equals the sum of planned rows dated that day that are not posted by today (any source, either sign; `balance.forecast_counts`). |
| `planned_income_counted` | Every planned inflow after today (typed-in or imported) is listed in the walk on its date and moves the daily points. This is the NMR-514 regression. |
| `walk_running_balance` | In the date-sorted upcoming + Processing walk, each day closes at the previous close plus that day's planned rows, starting from `points[today]`. Same-day order is the backend's, so only the close is pinned. |
| `first_negative_earliest` | `summary.first_negative` is the earliest negative across the sorted walk and the daily points, and is no later than the first negative daily point. |
| `scheduled_not_dropped` | Every active scheduled payment due in the window appears in upcoming / Processing / overdue, matched by payee or bank alias and due date ± 3 days. Never matched by amount, since bank amounts drift. |
| `known_schedule_present` | (gate fixture only) a Acme Loan-like schedule exists, so the check above is never vacuous. |

## Scheduled rows are materialized daily

`/api/projection` is read-only (NMR-449): it lists planned ledger rows, so a
scheduled payment shows only after `materialize_account` has inserted its
row. The backend now runs that once per business day for every active
owner of every account with an active template (`app/domain/scheduled_sweep.py`,
started in the app lifespan, also at startup). A transfer's other leg is
written on a later pass only when an earlier pass recorded that it skipped
that leg for lack of access. An owner who removed the link stays unlinked.
Before this, only the Home page materialized, and only for the account it
showed, so an
unopened account dropped a monthly bill once its date rolled into the next
month (`scheduled_not_dropped`, lab 2026-11-23). `NMR_SCHEDULED_SWEEP=off`
turns it off; tests set that and call the sweep directly
(`backend/tests/test_scheduled_sweep.py`).

## Live run (lab)

```sh
make smoke                                  # or:
/opt/homebrew/bin/python3 scripts/forecast_smoke.py
scripts/install-forecast-smoke-agent.sh     # daily 7:30 AM ET launchd agent
scripts/install-forecast-smoke-agent.sh --check
```

- Auth: the only POST is `/api/agent/auth` with the agent secret, read from
  the login Keychain (`nmr-agent-secret`) in-process. Everything else is GET.
- Stdout: `PASS name (N account(s))` / `FAIL name accounts=A1b2c3 reason`
  lines and a final `PASS|FAIL forecast_smoke`. Accounts show as aliases
  (`A` + 6 hex of a hash), never ids, names, numbers or amounts.
- Report: `~/parse-dev/smoke/forecast-latest.json` and
  `~/parse-dev/smoke/history/forecast-<date>-<time>.json`. Failure details
  carry dates and cent differences; payees are masked (`P` + 6 hex).
- Exit: 0 all pass, 1 a check failed, 2 could not run (backend down, auth).
- launchd: `com.parse.lab.forecast-smoke`, runs the copy at
  `~/parse-dev/smoke/bin/forecast_smoke.py` (re-run the installer after
  changing the script), logs to `~/parse-dev/smoke/launchd.*.log`.

## Posted, dated later

A cleared row the bank has already posted counts in `available` on
`posted_on`, even when `occurred_on` is later. The gate fixture includes one
(Gate Future Posted Fee, posted today, dated two days later) so
`available_formula` counts it on the post date. It is cleared, so it is not
in the forecast walk. The ledger list still filters on `occurred_on` unless
the caller passes `date_on=effective`.
