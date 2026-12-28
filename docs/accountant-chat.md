# Accountant chat (local Ollama)

The drawer in the app is Accountant. On a wide screen it is a 420px dock on the right. On a phone it is a bottom sheet. The header is a large centered portrait of the current tone (Soft, Straight, Tough, or Brutal), above the tone pills. The drawer does not open with a cash-floor greeting. Each reply keeps the portrait of the tone it was sent in. She talks to Ollama on this computer. It does not call a cloud model. After you sign in, open **Accountant**. The thread stays for the session. The box at the bottom says "Ask Accountant about your money…". Enter or Send asks her. Shift+Enter adds a line. While she works the thread stays on the current phase, starting with "Thinking…" and then labels such as "Checking runway…". A cold 14B answer can take one to two minutes. The replies come from `qwen3:14b` unless `NMR_ACCOUNTANT_MODEL` is set. The drawer reads `POST /api/accountant/chat/stream`. `POST /api/accountant/chat` still returns one JSON reply.

Tones are **Soft** (the default), **Straight**, **Tough**, and **Brutal**, in that order. A saved `tough` choice stays Tough. Tough is firm, does not swear, and calls out the pattern. Brutal is off until the first click, which asks: "Brutal mode swears and gets personal. Turn it on?" Brutal swears at the spending, leads with the exact cents, and stops after one or two sentences about that figure or merchant. It does not stack profanity, insult with nothing tied to the number, or mock a body or weight. It does not use slurs about race, ethnicity, religion, sexuality, gender, or disability, and it never tells them to hurt themselves. If they mention self-harm or suicide, Accountant drops the act and answers plainly and kindly. Each tone's prompt includes a style example. Accountant is told to use the user's real figures, never the example's $47.82, $212.40, or $53. The same tone is sent with the chat so her replies match the selected tone. All four tones are also on Settings.

Accountant is told the signed-in user's accounts that are on `NMR_HOUSEHOLD_ACCOUNT_IDS`, by id and name. If that list is unset or empty she is offered no accounts, and reads and writes are refused. If she names an account that is not on the list, the tool answer lists the allowed ids so she can retry. She does not see an example id in the prompt.

She can read balances, transactions, the month, runway, projection, schedules, envelopes, and what-if through the same functions the rest of the app uses. Category, merchant, ATM, refund, and largest-transaction questions use `category_spend` and `merchant_spend`: dates are `occurred_on`, counted rows match envelope spent (cleared, processing, and scheduled planned rows that are not a debt payment), category totals use the split with the parent's sign. She says scheduled when that part is above 0.00, and a merchant match is the parent amount once on payee or memo. A singular name uses the booked category only when that asked name is not itself a category. An empty category such as Tax stays empty even when Taxes has rows. When `matched` is false she says she found no matching rows, and every miss in the turn is named, with the date window and any similar categories or dates that do have rows. She does not scold that zero. A reply that says 0.00 is checked against the category or payee named in the question, including a category that returned no rows. Grocery matches Groceries. If that category has no rows, the 0.00 stays. If it has rows, the figure is gross unless the question says net, after refunds, after returns, or including refunds. Not net, not counting refunds, and without refunds stay gross. If several hits are unnamed, she names those categories and states no figure. She does not invent a figure just to put a number first. Soft, Straight, and Tough remove a swear and keep the sentence when it still reads. Brutal keeps one swear. A body or weight insult aimed at the user drops that sentence. If nothing is left she states the asked figure. A payee such as Fat Tuesday Bar, Body Shop, or Weight Watchers is not that insult. A privacy block or `ACCESS_DENIED` is "I'm not allowed to read that." Bad dates or bad input get a question about what to use. "I can't read that right now" is only a failed read. When `matched` is true, a `0.00` net is the figure. A false `$0.00` for a category that has rows is replaced from that scope. She does not recategorize a merchant. Envelope questions use `envelopes` for every allowlisted account. Assigned is the budget, spent includes processing, available is what's left, and `over` means available is negative. She says there is no envelope only when that category is missing on all of those accounts. Ready to Assign is the tool's `ready_to_assign`. `spend_history` is the same net by category for recent months. She can also propose a change: assign or move envelope money, set a month of envelope amounts (`propose_budget`), add a planned transaction, edit or skip a scheduled payment, or set the cash floor. A proposal writes nothing. The drawer shows a card with the account, amount, month, date, payee, and memo that Confirm will write, plus the before and after, to the cent. A budget card lists each category. Confirm and Cancel are on the card. Only Confirm applies the stored proposal, once, through the normal owner write. The write matches those stored fields. Payee, memo, and category text is sanitized and length-capped before it is stored. A proposal whose target changed since it was made is refused instead of overwritten. Setting the cash floor writes `floor_opening.amount`, the figure the floor readers use, and does not change `emergency_floor`. A request below the emergency floor is refused, `floor_opening.amount` stays as it was, and the reply says the effective floor stays at that emergency amount. A later cut to `emergency_floor` cannot drop the effective floor below an opening the owner already confirmed. The proposal expires in 10 minutes. A second Confirm is rejected. A viewer, an editor, and anyone else's proposal get 403. An account that is not on the household allow list is refused. The drawer is a dialog: Escape closes it, focus moves in, stays inside, and returns to the launcher. Replies, the thinking line, and proposal cards are announced in a polite live region. The applied change is written to the audit log, and the result shows up as one of Accountant's bubbles. She is told not to say the change happened before that. If a figure was not in a tool result, the API refuses the reply instead of showing an invented number. If Ollama is down, or `NMR_OLLAMA_URL` is not loopback or `host.docker.internal`, the drawer says **local model unavailable**. The tool loop is several model calls. The stream stays open until a `done` or `error` event, and nginx does not buffer `/api/accountant/`. If a data question gets a plain "I can check…" reply with no tool call, the backend nudges the model once to invoke the tool and answer with the books.

The drawer does not go through the MCP privacy gate. A masked MCP reader (`bin/run-stdio`) can answer `read_balances` and `read_month_summary` with `503 PRIVACY_GATE`, and `read_transactions` with `0.00` and no dates, even in personal mode. The owner's chat session reads the domain functions directly, so those figures and dates are the same ones the app shows.

## Run it locally

1. Ollama is running on this computer and has the model:

```bash
ollama pull qwen3:14b
ollama serve
```

2. In `.env` (this file stays uncommitted):

```bash
NMR_OLLAMA_URL=http://host.docker.internal:11434
# optional
# NMR_ACCOUNTANT_MODEL=qwen3:14b
# NMR_HOUSEHOLD_ACCOUNT_IDS=11,12
```

Set `NMR_HOUSEHOLD_ACCOUNT_IDS` on the API process in the Compose `backend` service. That service loads `.env` via `env_file: .env` in `docker-compose.yml`. Example, placeholder ids only: `NMR_HOUSEHOLD_ACCOUNT_IDS=11,12`. Without that variable, Accountant's reads and writes are off. Compose does not default the variable.

`127.0.0.1` is right only when the API is not inside Docker. `host.docker.internal` is this computer from the API container. Any other host is refused.

3. Rebuild and start the stack so nginx picks up the longer accountant timeout (360s; the old default is 60s):

```bash
docker compose up -d --build
```

4. Open `http://127.0.0.1:3010`, sign in as the owner, and open the Accountant drawer. A cold 14B answer can take a couple of minutes. The thread stays on "Thinking…" or the current tool label until the reply is done.

## Manual check, to the cent

Use personal mode (`NMR_DEPLOYMENT=personal`, the Compose default). Exact cents are shown to the owner. A viewer still gets bands.

Compare each figure in the reply to the screen, including the sign and the cents. They should match. The model is not allowed to round.

- **Available and projected.** Ask "What is available and projected?" Compare both numbers to Home.
- **Transactions.** Ask for this month's rows. Compare a payee, the signed amount, and the date to the register.
- **Month and envelopes.** Ask for this month's Ready to Assign and one envelope's assigned, spent, and remaining. She checks every allowlisted account. Compare to the Budget page. Ready to Assign is the figure on that page, not a balance.
- **Category and merchant.** Ask what you spent on a category in a month, and what you spent at a merchant. Compare the cents to the register, including a processing planned row and a refund. A category with no rows is a plain no-match that names the window, not a scolding and not a claim that nothing was spent.
- **Runway.** Ask for the cash floor and the low point. Compare to Runway.
- **Schedules.** Ask what is scheduled next. Compare the payee and amount to Schedules.
- **What-if.** Ask whether a one-time extra outflow on a date you name still clears. Compare `baseline_projected` in the reply to the projected balance on that date in Cash flow. The what-if figure is the tool's number for that extra outflow.
- **Down model.** Stop Ollama and ask again. The drawer says "local model unavailable" and does not keep a made-up balance.
- **Account numbers.** A payee that contains a long digit run should show as `[acct …` and the last four, not the full number.
- **Which account.** Ask what is in savings, then what is in checking. She should use the accounts on `NMR_HOUSEHOLD_ACCOUNT_IDS`, not a guessed id. An account that is not on that list is not hers to open. If the list is unset, she is offered no accounts.
- **A change.** Ask her to assign $25.00 to Groceries on Personal Checking. The card shows `0.00 → 25.00`. Cancel leaves the Budget page alone. Ask again, press Confirm, and the envelope on Budget matches those cents. The bubble after Confirm repeats them. Pressing Confirm again does not apply it a second time.
