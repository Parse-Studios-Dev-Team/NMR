# Household standing notes (template)

This file is the committed template. It has no real balances, account numbers, payees, or confirmation codes.

The accountant reads **`HOUSEHOLD.local.md`** in this directory. That file is gitignored. Do not commit it. Do not paste live balances, last-four digits, import keys, payees, or confirmation numbers into this example.

## Copy the real file before you pull

The commit that adds this template **deletes** the previously tracked `mcp-server/accountant/HOUSEHOLD.md`. A pull removes that working-tree file. Copy it aside first, then put it back under the gitignored name.

```bash
# 1. Before git pull
cp mcp-server/accountant/HOUSEHOLD.md "$HOME/nmr-HOUSEHOLD.md"

# 2. Pull (this deletes the tracked HOUSEHOLD.md)
git pull

# 3. Restore it where the accountant reads it
cp "$HOME/nmr-HOUSEHOLD.md" mcp-server/accountant/HOUSEHOLD.local.md

# 4. Confirm git will not pick it up
git check-ignore -v mcp-server/accountant/HOUSEHOLD.local.md
git status
```

`git status` must not list `HOUSEHOLD.local.md`.

If the pull already deleted the working copy, the old blob is still in history (this change does not rewrite history). Recover it, then move it to the local name:

```bash
git log -- mcp-server/accountant/HOUSEHOLD.md
git show <commit-that-still-has-it>:mcp-server/accountant/HOUSEHOLD.md \
  > mcp-server/accountant/HOUSEHOLD.local.md
```

A new desk with no real file yet: `cp HOUSEHOLD.example.md HOUSEHOLD.local.md` and fill in placeholders locally.

## Accounts

| Say | ID | Bank nickname |
| --- | --- | --- |
| Personal Savings | 101 | SAV (transfers mention CHK 0000) |
| Personal Checking | 102 | Demo Checking / CHK 0000 |
| Business Checking | 103 | — |

Always name the account. One account per import when you can.

## How work arrives

1. Account first.
2. Paste the register (screenshot or PDF). Include Processing rows. Do not skip them.
3. Say the job: *diff only*, *import what’s new*, *categorize*, or *full catch-up*.
4. Posted: `status=cleared`, `posted_on` = bank Posting date. Processing: `planned`, `occurred_on` = today, `posted_on` null. They count in available.
5. `source=import`, a demo `import_key`, stable `client_id`s. Never `v1-` keys for new bank lines.

Import keys in use (replace with this household’s real keys in `HOUSEHOLD.local.md` only):

- Personal Checking: `demo-checking-main`
- Personal Savings: `demo-savings-main`
- Business Checking: `demo-business-main`
- `client_id`: `YYYY-MM-DD|slug|signed-amount|1`

## Category conventions

- Wallet app payments to a person outside NMR: **Personal**. Not Transfer.
- Wallet app money in: **Income** unless it is a known inter-account transfer.
- Demo Deli: **Dining**.
- ATM withdrawal: **ATM**.
- Online marketplace: categorize by the items, not always Personal. Put the order id and items in `memo`.
- Example subscription is **$10.00**. Do not keep an old placeholder once the bank posts a different amount.
- Replace each bullet below with this household’s real merchant, amount, and ledger id in the local file. Do not commit those.

## Ready to Assign

Copy `get_snapshot`. Do not re-derive.

- From last month = prior month-end cash. Past / live: `available()`. Future month-end: `projected()`.
- Do not mint a starting-balance income row.
- Do not assign leftover Ready to Assign unless asked.

## Open product gaps

Link the Linear issue and write the operator rule. Do not paste live account ids, import keys, or balances into git.

## Housing

Example only: rent placeholder **$1000.00** on the 3rd. Housing assigned placeholder **$1500.00**. Copy the real split from `get_snapshot` into the local file.

## People and transfers

Use payee names from the bank. Example: Zelle from **ALEX EXAMPLE** **$10.00**, confirmation **DEMOCONF**. Both sides are **Transfer** until linked. Do not commit a real confirmation code.

## Catch-up

One bullet per open bank row: payee, amount, date, ledger id, and whether a second copy must not be booked. Keep that list in `HOUSEHOLD.local.md`.
