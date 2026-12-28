# Signed export (NMR-281)

The household shows the books to someone who does not live in the app by
**sending a file**. The owner — or the `is_automation` accountant — generates a
JSON (machine) or PDF (human) snapshot and emails or hands it over. Human
viewers and editors cannot. There is no live share link, no extra viewer
login, and no public registration.

A local remaining-month PDF for the morning email:

```bash
# agent auth → checking-only POST /api/export format=pdf → print the path
scripts/export-remaining-month-pdf
```

Omit `date_from` / `date_to` so cashflow is today through month-end. Checking
only; omit savings unless selected. Email stays outside this repo.

Revocation is not a door that expires. Stop sharing by not sending another
export.

## What is in the file

The two artifacts are the same payload:

- `generated_at` and `generated_by` (who made it)
- selected `account_ids` (checking does not include savings unless selected)
- `available`, `projected`, Ready to Assign, and envelopes from the same
  functions as `GET /api/snapshot` and `GET /api/envelopes`
- `cashflow` — Home Style E daily series from `account_projection` for the
  ledger window, or the remaining month of `as_of` when no window is set
- optional ledger rows when a date window is set
- `checksum` and `signature`

The human PDF is a one-page SIMPLE-cf layout of those numbers: Current
Balance, Safe to Spend (`max(0, lowest_running_balance − 50)`), the Style E
cash-flow chart, remaining and overspent envelopes, and a quiet SHA-256 /
HMAC-signed footer. It does not change how checksum or signature are
computed.

The file cannot write. There is no outsider HTTP surface.

A month package for an outside accountant wraps this signed export and adds
the CPA blocks (category nets, bank tie-out, refunds, owner draws,
uncategorized rows, 1099 candidates). Queuing that package does not email
anyone. See [month-package.md](./month-package.md).

## Verify a later copy

You are checking that the JSON was not edited after it was generated.

1. Load the JSON object.
2. Copy it and **remove** `checksum` and `signature`.
3. Canonicalize:

   ```python
   import hashlib, hmac, json

   body = {k: v for k, v in document.items() if k not in ("checksum", "signature")}
   raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
   ```

4. **Checksum** — anyone with the file:

   ```python
   assert hashlib.sha256(raw).hexdigest() == document["checksum"]
   ```

5. **Signature** — the household that generated it, using the same `SECRET_KEY`
   that signed the file:

   ```python
   assert hmac.new(secret_key.encode("utf-8"), raw, hashlib.sha256).hexdigest() == document["signature"]
   ```

The PDF prints the checksum so a human copy can be matched to the JSON.

If either check fails, the copy was modified. Generate a new export if you
still want to send the books.
