# Ready to assign: definition (2026-10-27)

**NMR Ready to assign** = cash carried in from last month
\+ this month's income, **cleared and planned**
− what is assigned to envelopes
− cash overspending
\+ released leftovers (locked month).

Planned income counts. This is a forecast budget (CEO rule, 2026-10-27).

## How other apps define it (researched 2026-10-27)

| App | Name | Counts future/planned income? |
|---|---|---|
| YNAB | Ready to Assign | No: only money already in your accounts that isn't assigned yet. |
| Monarch (flex/category budget) | Left to budget | Yes: planned (budgeted) income minus budgeted expenses. |
| EveryDollar | Left to budget | Yes: planned monthly income minus planned expenses (zero-based). |

NMR uses YNAB's carry-in of real month-end cash, plus EveryDollar/Monarch's
planned income for the month.

## Keeping it honest

Because planned pay counts, every read that returns Ready to assign also
says how much of it is planned:

* `GET /api/accounts/{id}/month-summary` and MCP `read_month_summary`:
  `ready_to_assign_parts` {from_last_month, cleared_income, planned_income,
  assigned_and_adjustments} (these sum to `ready_to_assign`), and
  `ready_to_assign_without_planned_income`.
* `GET /api/envelopes`: `planned_income_in_ready_to_assign`.

Agents must tell owners how much of Ready to assign is planned pay. If
planned pay doesn't arrive, Ready to assign falls and envelopes may go
over.
