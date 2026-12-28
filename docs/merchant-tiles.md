# Merchant tiles on the ledger

A register row shows one 40px merchant tile. The old category circle is gone. The tile is the category cue. A 12px corner dot on that tile shows income or expense, and the line under the payee reads `Category · Status`. No other screen uses these tiles.

## Where the pixels live

The PNGs are static files in `frontend/public/merchant-tiles/`. The row displays the 64px file at 40px so the square stays sharp. The ship manifest is `frontend/src/merchantTiles/manifest.csv`, bundled with the frontend. The browser loads a tile from this app. It does not call a logo service. Pack tiles are files under `merchant-tiles/64/`. The padded rebuild is not used.

## How a row picks a tile

The payee and the category are already on the ledger entry. `matchMerchantTile` runs in the browser:

1. Normalize the payee: trim, collapse spaces, uppercase.
2. Scan the pipe-separated `aliases` column on merchant rows. Generic rows are not part of this scan. The longest alias contained in the payee wins. BP/Circle K beats BP. Amazon Prime beats Amazon. iCloud+ and AppleCare+ land on Apple. An Acme Bank ATM payee lands on that tile. A payee that only says ATM uses the generic cash tile.
3. If no alias matches, the row category picks a generic tile: dining, groceries, fuel, subscription, fees, transfer, payroll-income, person-to-person, cash-atm, haircut, medical, rent-housing, or utilities. A category matches a slug, or an alias on that generic row (`Income` → payroll-income, `Housing` → rent-housing, `Vehicle` → fuel, `Entertainment` and `Subscriptions` → subscription, `Health`, `Medication`, and `Healthcare` → medical, `bank fee` and `Bank Fees` → fees). Matching ignores case. Household, Personal, Conveniences, Debt, Insurance, Nicotine, and any other category use the other tile.
4. The matcher returns only paths listed in the manifest. It does not draw or invent a logo.

No merchant string is sent to an AI or any other service to choose the tile.

## Corner dot and the status line

The merchant tile stays the category cue. `matchMerchantTile` still resolves NMR-527 aliases (`Subscriptions`, `Medication`, `Healthcare`, `Bank Fees`) to the existing generic tiles. The 12px corner dot follows the amount’s sign, from `flowDotForAmount` in `frontend/src/flowDot.js`. A positive amount, the In column, is Income and uses `--nmr-teal` (`#0aa8a8` in Light, `#5B9A8B` in Warm Graphite). A negative amount, the Out column, is Expense and uses `--nmr-pink` (`#fd2f80` / `#C96B7A`). Zero and blank amounts have no minus sign, so they default to Income, the same side as the In column. A leading minus, including `-0.00`, is Expense so the dot matches Out. No new hex. The cream ring and `#00092B` hairline stay. Each dot’s `title` and `aria-label` are exactly `Income` or `Expense`. A quiet legend under the Register heading shows those two dots. Nothing about the payee or the dot is sent to a model.

The muted line under the payee is still the category name, a middle dot (U+00B7) with spaces, and the status label (`Vehicle · Planned`, or `Groceries · Stale`). Status is text only. The separator is drawn a step larger than the 12.5px line so the dot does not read as a hyphen. The separate status pill is not on the row.

Amounts on the row use thousands separators (`3,200.00`). From the `md` breakpoint up, the same tile and dot sit in the Payee cell of a Date / Payee / Out / In table, with a 12px gap. Out and In are the signed amount split for display, without the sign. The Balance column stays hidden until a row carries a real running balance. This screen does not sum one beside `available()` and `projected()`.
