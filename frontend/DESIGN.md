# NMR-280 — four-screen hierarchy

Source of truth: `design/AGENT_HANDOFF.md`. Tokens are copied from `design/theme.css` / `design/theme.json`. Header logo is the traced `design/nmr-logo.svg` asset (ink NO MORE on paper). Do not invent brand / income / expense / attention hex. Chrome is Inter; display is Newsreader for page titles and hero money only (NMR-285). Icons are Phosphor Regular via `frontend/src/icons.jsx`. Never rebuild the wordmark in CSS.

## Home

- **Primary:** `available` for the selected account (one large number). Same value as `GET /api/accounts/:id/balance` / MCP `get_snapshot`. Home chrome is Option A Status twin: soft teal wallet icon, Newsreader hero, spendable/floor chips. No yellow left rail. Height pairs with RTA B (`min-height` 240).
- **Secondary:** next dip, ready to assign (All assigned / Balanced chip at $0; over-assigned / covering overspend when negative; same ReadyToAssignBlock as Budget), and `projected` as **one curve**. Short upcoming list under the curve.
- **Hidden:** Weekend Spend, Agent Note, Hire, Shop, second running totals, extra chart series. Scheduled templates stay below the fold (NMR-283). Leftover drawer lists envelopes with remaining > $0 and ≤ 10% of money assigned this month (imprint + adjustments > 0). Funded remaining $0 is Allocated, not Low. Overspent stays on the this-month strip, not Leftover. Unfunded zero/zero envelopes are excluded; quiet empty when nothing to trim.

## Ledger

- **Primary:** payee, signed amount, dates, status.
- **Secondary:** filters, add/edit form, splits.
- **Hidden:** carnival chrome. Planned rows read as **Processing** (yellow italic). Selected row = 3px yellow left hairline. Expense amounts coral; income teal.

## Budget

- **Primary:** Ready to assign.
- **Secondary:** envelopes — assigned / spent / remaining. MONTH FLOW (income vs expenses) under the left-in-envelopes hero: teal income, coral spend glyphs, ink expense amounts. Overspent = coral. On track = teal. Low and Allocated = yellow attention. Allocated is remaining $0 with assigned money spoken for (planned/pending or cleared). Pink is brand, never “bad.”
- **Hidden:** rainbow category accents, weekend widgets.

## Settings (NMR-325)

- **Primary:** Connection — Home network LAN URL + Copy link; Snapshot save / last synced.
- **Secondary:** On LAN / On network / None yet pills. Offline and stale banners live on Home. System (version, build date, database, backup) stays collapsed until opened, for household operators only.
- **Hidden:** WAN tunnel, guest LAN, offline writes. Household user admin stays on Accounts.

## Accounts

- **Primary:** account list + `available` per account.
- **Secondary:** create account; opening statement is the only set-balance control; reconciliation after record.
- **Hidden:** a fifth page. Household user admin stays on this screen (NMR-279), not a nav item.
