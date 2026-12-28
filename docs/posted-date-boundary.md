# Posted-date statement boundary

A cleared row belongs to the statement that contains its `posted_on`. When
`posted_on` is empty, the row stays on `occurred_on` (the date the bank
authorized it).

`available()` starts at the statement ending and adds cleared rows whose
period date is after `period_end`. Reconciliation lists rows on or before
`period_end` as already inside that ending. Both use the same period date.

An authorized-date cut counts a row in the closed month when it was authorized
on or before the statement date, even if the bank posted it later. That row is
on the next statement. The books then drift from the bank.

On the four fake-shop demo feeds, a 2026-07-31 authorized-date cut misses
three shops. A `posted_on` cut ties all four to the penny.

| Shop | Authorized-date books | Bank (`posted_on`) |
| --- | --- | --- |
| Cigar | 64,501.61 | 66,080.18 |
| Alterations | 59,277.16 | 57,890.84 |
| Water | 12,135.30 | 12,454.20 |
| Cleaning | 64,660.59 | 64,660.59 |

The feeds and the Decimal recompute are in
`backend/tests/test_fake_shop_statement_cut.py`.
