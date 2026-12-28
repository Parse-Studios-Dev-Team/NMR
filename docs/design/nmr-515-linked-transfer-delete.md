# NMR-515 — Deleting a transfer that touches two accounts

**Status:** Option 1 is implemented. The sections above are the approved design. [As built](#as-built) is what the code does now. No household rows were changed.
**Ticket:** NMR-515
**Code reviewed:** `dev` at `a014b37` (24 October 2026).

This note is for a reviewer who needs to explain the behavior to a small-company IT person. The file and function names are there so an engineer can check the claim. The opening section is the whole finding.

## Read this first

A linked transfer is one movement of money stored as **two rows**: one in each account, pointing at each other. Personal checking might say "−$300 to the business account." The business account says "+$300 from personal checking."

**What happens today when a scoped agent deletes one side.** A scoped agent is a login that can see only some accounts. The example in the ticket is the accountant agent, which can see personal checking and cannot see the business checking account. The accountant can ask to delete the personal-checking half. The server starts the work, then discovers the accountant is not allowed to touch the business account, and answers **403 Access denied**. The web request then **throws the whole attempt away**. Both rows are still in the database, still linked. A half-finished delete is not saved.

**What is still wrong.** The safety comes from the web request's "undo on error" rule, not from the delete function itself. The function changes the first account *before* it checks permission on the second account. Any caller that saved its work anyway would leave the two accounts inconsistent. A few scheduled-item paths also delete the other account's row without checking that the caller can see it.

**Recommendation.** Check permission on **both** accounts before changing anything. If the other account is not granted, change nothing and return 403. If the caller is not granted the row they named, keep today's 404 and change nothing. If both grants succeed, delete both rows in the same database transaction, then save. A row stays unless both sides are deleted together.

That recommendation does **not** give a scoped agent a new power. The accountant still cannot erase a transfer into an account they cannot see. Someone who is granted both accounts deletes it. That is the same rule the rest of the product already uses: every read and write is limited to accounts granted to that login.

## Words used here

| Word | Meaning |
| --- | --- |
| Account grant | A row in `user_accounts`. It is the list of accounts a login may see and change. There is no separate "coordinator" role in the code. |
| Scoped agent | A normal user (often an editor) with an agent credential and a short grant list. The accountant in the tests is an editor granted two accounts and denied a third. |
| Linked transfer | Two `ledger_entries` rows. Each row's `linked_entry_id` points at the other row. |
| Transaction | One database unit of work. Either every change in it is saved, or none of them are. |
| 403 | "You are not allowed." The other account's name is not included. |
| 404 | "That row is not in your books." Used when the row the caller named is on an account they were not granted. |

Roles that may write the ledger, once they also hold the account grant, are `super_admin`, `admin`, `owner`, `editor`, and `arch` (`LEDGER_WRITERS` in `backend/app/auth/roles.py`). A `viewer` is refused before any delete work starts. The shared `automation` user skips the role check and is still limited by its grants. Startup grants that user every active account (`_grant_automation_active_accounts` in `backend/app/schema.py`). A per-user agent credential does not.

## How the pair is stored

Creating a transfer already checks both accounts first. `create_entry` in `backend/app/domain/ledger.py` calls `require_owned_account` on the source account and on `transfer_account_id` before it writes the counterpart. A scoped agent cannot create a link into an account they cannot see. Links they *can* see on their own side were created by a login that held both grants, or they arrived with migrated data.

The database will not delete the pair for us:

- `linked_entry_id` is `ON DELETE SET NULL` (`backend/app/schema.py`). Deleting only one row would leave the other row in place and clear its pointer.
- Category splits (`ledger_splits`), search embeddings (`ledger_embeddings`), and dismissed-duplicate pairs (`dismissed_pairs`) are `ON DELETE CASCADE`. They disappear with their ledger row.
- A statement line's `matched_entry_id` has no `ON DELETE` action, so Postgres refuses to delete a ledger row a statement line still points at. The delete code clears those pointers first.
- A floor-plan match (`floor_transfers.matched_entry_id`) is `ON DELETE SET NULL`. The delete code also sets the floor row back to scheduled before the ledger delete.

So "delete the transfer" means: in one transaction, clear statement matches, release floor matches, reverse any debt payment on those rows, delete both ledger rows (cascading splits, embeddings, and dismissed pairs), and write one audit row per deleted ledger row.

## Current delete flow

Two doors share this function:

1. A person or agent calls `DELETE /api/ledger/{entry_id}` (`delete_ledger` in `backend/app/routers/ledger.py`). The MCP tool `delete_transaction` (`mcp-server/src/tools.py`) is only that HTTP call. It requires `confirm: true` in the tool wrapper, then sends the same DELETE. MCP does not delete by itself.
2. `delete_entry` (`backend/app/domain/ledger.py`) is also used when an import batch is removed (`remove_import_batch`).

`delete_entry` loads the row with `_owned_entry`. That join requires a grant on the **source** account. No grant means **404** and no further work. A grant means it calls `delete_entry_and_linked`.

`delete_entry_and_linked` then does the following, in this order. Line numbers are from `backend/app/domain/ledger.py` at `a014b37`.

1. Release the floor match on the source row (`release_floor_match`, about line 1220).
2. Load the source row.
3. If a user is present, reverse that row's debt payment (`reverse_entry_debt`, about line 1223). This writes the debt balance.
4. Load the other side, if `linked_entry_id` is set.
5. Clear statement-line matches that point at the source row (about line 1225).
6. Set the source row's `linked_entry_id` to null (about line 1229). The other row still points back.
7. If there is another side:
   - Release the floor match on the **other** account's row (about line 1234).
   - **Only now** call `require_owned_account` on the other account (about line 1236). No grant raises 403 `Access denied` (`backend/app/utils/account_access.py`).
   - After that check: reverse the other row's debt, clear its statement matches, clear its link, `DELETE` it, and audit it.
8. `DELETE` the source row and audit it (about line 1255).

The 403 is raised **before either `DELETE`**. It is raised **after** the source row has been unlinked, its statement match cleared, its debt reversed, and floor matches released on both sides.

```mermaid
sequenceDiagram
    participant Caller as Caller (accountant, owner, or MCP)
    participant API as DELETE /api/ledger/{id}
    participant Fn as delete_entry_and_linked
    participant DB as One database transaction

    Caller->>API: Delete the row I can see
    API->>Fn: delete_entry (source grant already checked)
    Fn->>DB: Release floor match on my row
    Fn->>DB: Reverse debt on my row
    Fn->>DB: Clear statement match on my row
    Fn->>DB: Unlink my row
    Fn->>DB: Release floor match on the other row
    Fn->>DB: Am I granted the other account?
    alt Not granted
        Fn-->>API: 403 Access denied
        API->>DB: Roll back every change in this request
        API-->>Caller: 403. Both rows still present and still linked.
    else Granted
        Fn->>DB: Delete the other row, then my row
        API->>DB: Commit
        API-->>Caller: Both rows removed
    end
```

The roll back is `get_db` in `backend/app/database.py` (about lines 77–85). The connection commits only when the request finishes normally. Any exception, including the 403, rolls the connection back and re-raises. FastAPI turns that into the 403 response. Reads from any other connection use committed data, so they never see the in-progress unlink.

`require_owned_account` checks `user_accounts` only. It does not look at the role. An admin who has not been granted the other account gets the same 403 as the accountant. An editor or owner who **has** been granted both accounts can delete the pair. The existing happy-path test (`test_delete_transfer_removes_both_sides` in `backend/tests/test_ledger_transfers.py`) uses the admin login, and that login is granted both accounts in the test setup.

What the accountant sees when they read their half is already redacted. `serialize_entry` (same file, about lines 167–173) returns `linked: {redacted: true}` and hides `linked_entry_id` when they lack the other grant. The scope tests cover that read. They do **not** cover deleting the owned half of the link. They delete the hidden row, which fails the source-grant check with 404.

## Is a partial delete saved today?

**On the HTTP delete, no.** Both ledger rows stay. The link stays. Statement matches, floor matches, debt balances, and the audit log stay as they were, because those earlier writes are inside the request transaction and the 403 rolls it back.

Checked paths:

| Path | What a missing grant does | Is a half-delete saved? |
| --- | --- | --- |
| `DELETE /api/ledger/{id}` and MCP `delete_transaction` | 403 inside `delete_entry_and_linked`, then `get_db` rolls back | No |
| `POST /api/ledger/import-batch/remove` with `confirm: true` | Calls `delete_entry`. A 403 is re-raised (`remove_import_batch` only swallows 404). The whole request rolls back, including earlier rows in that same removal. | No |
| Import `removed_pending_ids` (`_remove_dropped_pendings`) | Same function, same 403. `import_batch` is documented all-or-nothing, and it runs inside `get_db`. Pending removal runs before the new rows are inserted, and a 403 throws away the whole import. | No |

Nothing in `delete_entry_and_linked`, `release_floor_match`, or `reverse_entry_debt` commits on its own. They use the connection they were given.

**The function is still unsafe to call from anywhere else.** The permission check is step 7, and the first writes are steps 1–6. A caller that caught the 403 and then committed, or a caller that used a connection that saves each statement immediately, would persist this shape:

- The source row is still there, with `linked_entry_id` cleared.
- The other row is still there, still pointing at the source.
- The source statement match is cleared. The other account's floor match is released. The source debt balance is restored.
- Neither ledger row is deleted.

That is the inconsistent pair the ticket is worried about. It is not what the HTTP door saves today. It is what the next caller will save if we leave the order as it is. The hard guarantee has to live in the function: **no write until both grants succeed.** The request roll-back stays as a second lock, not the only lock.

There is a second hole that does save a delete, and it skips the check entirely. See the next section.

## Other doors that remove the other account

These are in scope for the same guarantee. Fixing only `DELETE /api/ledger/{id}` would leave them.

`_counterpart_is_off_limits` in `backend/app/domain/scheduled.py` is the guard that means "retiring this row would write an account the user does not own." If `user_id` is missing, the guard returns **false** (it treats the row as allowed). Several callers omit `user_id`, so the guard does not run and the other account's planned row is deleted:

| Caller | File | What it does today |
| --- | --- | --- |
| `stop_future_scheduled` | `scheduled.py` | Calls `_delete_planned_and_linked` with no user. Deletes the other side, then the planned source rows. |
| `delete_scheduled` | `scheduled.py` | Same. |
| Schedule update that sets the template inactive | `scheduled.py` (`update` path, the `else` of `if row["active"]`) | Same, then prunes. |
| `_deactivate` | `backend/app/domain/debt_schedule.py` | Same. |
| `_prune_fulfilled_scheduled_planned` | `scheduled.py` | When a user id is passed and the other account is off limits, it skips the row. When the user owns both, or when no user id was passed, it calls `delete_entry_and_linked` **without** a user id, so both rows are deleted and the debt reversal inside that function does not run. `materialize_account` is one caller, and it forwards whatever user id it was given, including none. |

`fulfill_planned_against_cleared` does the safer thing: it checks the guard and, when the other side is off limits, **skips** the row. It does not delete either side. When the caller does own both, it passes `user_id` into `delete_entry_and_linked`.

`_delete_counterpart_only` (relinking a transfer onto a different account) already calls `require_owned_account` **before** it unlinks or deletes. That is the order the pair-delete should copy. Relink behavior itself is unchanged by this design.

## Options

### 1. Check both accounts, then delete both, or delete neither

Before any update or delete, require a grant on the source account and, when a counterpart exists, a grant on the counterpart's account. Then do the existing cleanup and both deletes in the same transaction. On failure, the function has written nothing. `get_db` still rolls back if a later step raises.

**For the household.** The accountant asks to delete the transfer. They get a clear refusal. Personal checking and the business account are unchanged. A person granted both accounts deletes it, and both rows disappear together.

**Pros**

- Matches the rule already used to create a transfer and to read one: no grant, no write.
- The smallest change. No new table, no new permission, no waiting state.
- An IT reviewer can draw it in one sentence: both accounts allowed, then both rows removed, or nothing happened.
- Audit stays what it is today: one delete audit per row, written in the same transaction as the delete, so a refused attempt leaves no audit row either.

**Cons**

- A scoped agent still cannot finish the delete. Someone with both grants has to do it. That is the current practical outcome, made safe.
- Import-batch removal and "the bank dropped this pending row" fail the whole request when one row links to an account the importer cannot see. They already fail that way because of the 403. The difference is they will fail cleanly, before any unlink.

**Security.** Least privilege stays intact. The error must not name the other account or its id. The accountant already knows a hidden link exists (`linked: {redacted: true}`). The message can say the transfer touches an account they cannot change, and that nothing was deleted. An admin role does not bypass `user_accounts`. Giving admins a silent bypass would let one login change books it was not granted, which breaks the user-scoped rule.

### 2. A delete request the other owner confirms

The accountant's delete creates a request and deletes nothing. A login granted the other account confirms. The confirm step runs option 1's transaction: both grants (the confirmer must hold the other account; the original requester's source grant is re-checked), then both deletes, or neither.

**Pros**

- The accountant can start the conversation without holding the business-account grant.
- The person who can see the business row is the person who agrees to remove it.
- The same all-or-nothing transaction still does the actual delete, so the hard guarantee holds at confirm time.

**Cons**

- A new stored state ("please delete this pair") that can sit forever, be confirmed twice, or be confirmed after the rows have changed. Expiry, cancel, and "the row is gone" all need tests.
- The request itself must be redacted. If the accountant can read the business account's name, amount, or id off the request, the request leaks the book they were denied.
- The product has an `approvals` table. It exists so an audit row can prove a server-side approval. It is not a queue of user-facing delete requests. Reusing it for this would mix two jobs.
- More surface before a deploy that is blocked on this gap: a table or status, an HTTP or MCP confirm tool, and setup text for both agents.

**Security.** Stronger as a two-person rule, and easy to get wrong in the redaction. The confirmer must be granted the other account at confirm time, not merely "anyone who knows the request id." A scoped agent must not be able to confirm their own request.

### 3. An explicit, audited permission to delete the pair

Add a grant that means "this login may delete a transfer between account A and account B" even when they cannot otherwise see account B. The delete still happens in one transaction after that permission is checked.

**Pros**

- The accountant could finish the delete without a second human.
- The audit log would record that the special permission was used.

**Cons**

- Deleting the business row changes that account's balance, statement match, floor plan, and debt. That is a write to an account the login cannot read. An audit row records the write after the fact. It does not prevent it.
- Success tells the scoped agent the hidden side was removed, which confirms the hidden book's amount and that the row existed.
- It is a second permission list beside `user_accounts`. The two lists will drift. Small-company IT will ask "who can delete our checking rows?" and the answer will be two matrices.
- It fights the redaction work already shipped: the API hides the other side, then a special grant erases it.

**Security.** This is a privilege expansion. It should not ship as the fix for a consistency bug.

## Recommendation

**Ship option 1.**

The deploy is blocked because a delete might leave the two accounts inconsistent, and because the check happens too late. Option 1 removes that inconsistency and keeps the grant rule. Option 2 is the right follow-up only if the household decides a scoped agent must be able to *start* a cross-account delete and have the other owner finish it. Option 3 should not be used for this ticket.

The hard guarantee, for every path that removes a linked pair:

> Every ledger row stays unless both sides are deleted together, in one transaction, and only after the acting user is granted both accounts. A refused delete writes nothing.

Concrete rules for the implementation that follows this design:

1. `delete_entry_and_linked` checks both grants before `release_floor_match`, debt reversal, statement unmatch, unlink, or `DELETE`. A missing counterpart grant raises 403 and has written nothing. A missing source row, or a source account the caller is not granted, stays 404 from `_owned_entry`, also with no writes.
2. User-triggered callers always pass `user_id`. The "skip the check when `user_id` is missing" behavior is not available to HTTP, MCP, import removal, schedule stop, schedule delete, schedule deactivate, or debt-schedule deactivate.
3. Automatic fulfill keeps today's skip: if the other side is off limits, leave both planned rows alone. Do not delete one of them.
4. Stopping, deleting, or deactivating a schedule that has a planned row linked to an ungranted account refuses the whole action with 403 and leaves the schedule and both planned rows unchanged.
5. When the user owns both accounts, behavior stays the one the transfer tests already cover: both rows, their splits, their embeddings, and their dismissed pairs are removed; statement lines are unmatched; floor matches return to scheduled; debt payments are reversed; two delete audit rows are written; one commit saves all of it.
6. The 403 body does not include the other account's name or id. Suggested detail: `This transfer is linked to an account you cannot change. Nothing was deleted.`
7. No admin bypass of `user_accounts`. The shared automation user can delete a pair only because it is granted the accounts, not because it is automation.
8. Lock both ledger rows (`SELECT … FOR UPDATE`) after the grants succeed and before the deletes, so two overlapping deletes cannot each remove one side.

```mermaid
flowchart TD
    A[Delete requested] --> B{Caller granted the source account?}
    B -->|No| N404[404. Write nothing.]
    B -->|Yes| C{Row linked to another account?}
    C -->|No| D[Delete this one row in the request transaction]
    C -->|Yes| E{Caller granted the other account?}
    E -->|No| N403[403. Write nothing. Both rows stay linked.]
    E -->|Yes| F[Lock both rows]
    F --> G[Clear matches, reverse debt, delete both rows, write both audits]
    G --> H[Commit once]
```

A single unlinked row the caller owns still deletes as one row. That is not a pair, so there is no second grant.

## Test plan

The implementation tests are in `backend/tests/test_linked_delete_authz.py`, against PostgreSQL (`TEST_DATABASE_URL`), the same way `backend/tests/test_agent_user_scope.py` and `backend/tests/test_ledger_transfers.py` run. The list below is the behavior those tests lock in.

Two kinds of test belong in that work:

- **Locks.** The HTTP and MCP delete of a cross-account pair already returns 403, and `get_db` already rolls the writes back. A test that only looks at committed rows after that 403 is green today. Keep it. It stops a later change from saving a half-delete.
- **The new red test.** Call `delete_entry_and_linked` and read both rows on that same connection, before any roll back. Today the source row is already unlinked when the 403 fires, so this assertion fails. After the reorder it passes, with no write at all. The schedule stop and schedule delete cases are also red today: those doors delete the other account's planned row instead of refusing.

Use the existing accountant-style fixture: an editor with an agent credential, granted personal checking, denied the business account, plus a pair of linked ledger rows. Seed a statement-line match, a floor match, and a debt application on the source when the assertion needs them. Read the committed database with a second connection after the HTTP call returns, so the test sees what `get_db` actually saved.

| Case | Who | Action | Expect |
| --- | --- | --- | --- |
| Scoped agent, owned half of a cross-account pair | Editor granted only the source | `DELETE /api/ledger/{source}` and MCP `delete_transaction` with `confirm: true` | 403. Both rows exist. Both `linked_entry_id` values still point at each other. Statement match, floor match, debt balance, and `audit_log` are unchanged. Response body has neither the hidden account name nor its id. |
| Scoped agent, hidden half | Same editor | Delete the business row id | 404. Both rows unchanged. |
| Scoped agent, unlinked row they own | Same editor | Delete that row | 200. That row is gone. No other account is touched. |
| Owner granted both | `owner` | Delete either side | 200. Both rows gone, splits and embeddings gone, two delete audits, statement lines unmatched. |
| Owner granted one | `owner` | Delete the side they own | Same refusal as the scoped agent. Role does not bypass the grant. |
| Admin granted both | `admin` | Delete either side | Same success as the owner. |
| Admin granted one | `admin` | Delete the side they own | Same 403 refusal. Documents that admin is not a bypass. |
| Viewer granted both | `viewer` | Delete | 403 `Insufficient permissions` from the role gate. Both rows unchanged. |
| Two humans, one account each | User A owns personal, user B owns business | Each deletes the row they own | Each gets 403. Both rows stay. |
| Stranger | No grant on either | Delete either id | 404. Both rows stay. |
| Import-batch confirm | Scoped editor | `confirm: true` on a batch whose rows include a cross-account link | 403. Every row in the batch still present, including ordinary rows that are not links. |
| Dropped pending on import | Scoped editor | Batch whose `removed_pending_ids` hits a linked processing row on an ungranted counterpart | 403. No new rows from that batch, and the pending pair still present. |
| Stop or delete schedule | Scoped editor | Template on their account whose planned row links to the hidden account | 403. Schedule still active. Both planned rows still present and still linked. |
| Fulfill | Scoped editor | Cleared bank row would retire a planned transfer into the hidden account | The planned pair is left in place. The cleared bank row stays. |
| Happy path regression | Admin granted both | Existing `test_delete_transfer_removes_both_sides` | Still removes both sides. |
| Ordering regression | Domain call on a test connection | Invoke `delete_entry_and_linked` for a user who lacks the counterpart grant, then `SELECT` both rows on that same connection before roll back | Both rows still linked. Proves the function itself did not write, rather than relying on `get_db` to undo a write. |

MCP and HTTP must agree, because MCP is only the HTTP client. One test through `NmrHttpClient.delete_transaction` is enough beside the HTTP tests.

## What the setup docs need to say

The implementation pull request adds the following. This design pull request does not edit those files.

**`mcp-server/README.md`**, in the `NMR_AGENT_USER_SECRET` paragraph:

> A per-user agent can delete a linked transfer only when that user is granted both accounts. If the other account is outside the grant, the delete returns 403 and both rows stay. The shared `NMR_AGENT_SECRET` automation user can delete the pair only because it is granted the accounts it should see. Grant both accounts to the login that is supposed to delete transfers between them. Do not add a second permission for this.

**`mcp-server/accountant/INSTRUCTIONS.md`**, under "Confirm-gated deletes":

> `delete_transaction` on a row whose other side is an account you are not granted returns an error and deletes nothing. Do not retry it, and do not delete only the side you can see. Tell the human that someone granted both accounts has to delete the transfer. `stop_scheduled` and `remove_import_batch` follow the same rule: if any linked row is outside your grants, the call changes nothing.

**`mcp-server/ATTACH.md`**, next to the grant instructions:

> Grants are the delete boundary as well as the read boundary. An agent credential for one checking account cannot remove a transfer into another account, and it will not leave that transfer half-deleted.

**`docs/ops/remove-import-batch.md`**, in the confirm section:

> If the dry-run lists a linked counterpart account this login is not granted, do not confirm under that login. The confirm will be refused and will delete nothing, including the unlinked rows in the batch. Run the confirm as a user granted every counterpart account in the dry-run, after the backup.

No doc should name household account ids, the 11/19 or 12/19 transfers, or row ids 16383 and 16385. Those deletes stay out of git and out of this work.

## Out of scope

- The design review added no production code. The implementation that followed is in [As built](#as-built). It does not migrate data or deploy.
- No delete, script, or dry-run against live rows, including the 11/19 and 12/19 transfers (ledger rows 16383 and 16385).
- No change to how a transfer is created, how balances are computed, or how redacted reads look.
- No new role and no admin override of `user_accounts`.
- Option 2's request queue, if the household wants it later, is a separate ticket. It still has to call the option 1 transaction at confirm time.

## Hand-off for the implementation

1. Add the tests in the table above. Start with the ordering regression and the schedule stop/delete cases, which fail on today's code. The HTTP 403 lock should pass before and after the reorder.
2. Reorder `delete_entry_and_linked` so both grants run before any write, and thread `user_id` through the scheduled and debt-schedule doors.
3. Re-run the ledger, agent-scope, scheduled, and import-batch tests.
4. Add the four doc paragraphs in the same implementation pull request.

## As built

`delete_entry_and_linked` in `backend/app/domain/ledger.py` now resolves the pair and checks both grants before it changes anything. The check is `_require_linked_delete_grants`. A missing grant on the source account is 403 `Access denied`. A missing grant on the other account is 403 `This transfer is linked to an account you cannot change. Nothing was deleted.` That message does not include the other account's name or id. `DELETE /api/ledger/{id}` still answers 404 when the row the caller named is not on an account they are granted (`_owned_entry`), and that 404 also writes nothing.

After both grants succeed, the function locks both ledger rows (`SELECT … FOR UPDATE`, lowest id first), checks the grants again in case the link changed, and only then releases floor matches, reverses debt, clears statement matches, unlinks, deletes both rows, and writes both audit rows. Those writes share the caller's transaction. A refused call has written nothing on that connection, so committing afterwards still leaves the pair in place. Request rollback in `get_db` remains a second lock.

```mermaid
flowchart TD
    A[Delete one side of a transfer] --> B[Load both rows. No update yet.]
    B --> C{Caller granted the source account?}
    C -->|No| N403a[403 Access denied. Write nothing.]
    C -->|Yes| D{Other side exists?}
    D -->|No| F[Lock this row]
    D -->|Yes| E{Caller granted the other account?}
    E -->|No| N403b[403. Name the link, not the account. Write nothing.]
    E -->|Yes| F2[Lock both rows and check the grants again]
    F --> G[Clear matches, reverse debt, delete, audit]
    F2 --> G
    G --> H[Caller commits once]
```

Schedule stop (`stop_future_scheduled`), schedule delete (`delete_scheduled`), and debt-schedule deactivate (`_deactivate` in `backend/app/domain/debt_schedule.py`) pass the acting user id into `_delete_planned_and_linked` with `refuse_off_limits=True`. That helper reads every planned pair first. If any counterpart account is outside the user's grants, it raises the same 403 before it unlinks or deletes any row, and before stop, delete, or deactivate marks the schedule inactive. Turning a schedule off through `update_scheduled` uses the same refuse check before any ledger delete. That path saves the template row first; a 403 leaves the ledger pair untouched, and the request transaction rolls the template write back with everything else. Automatic fulfill still skips an off-limits pair and leaves both planned rows alone. Prune does the same skip, and now passes the user id into `delete_entry_and_linked` so a user-present prune is checked inside that function too.

Tests live in `backend/tests/test_linked_delete_authz.py`. The one-grant case reads the pair, the statement match, the floor match, and the debt balance on the same connection after the 403, then commits, and reads them again. The setup paragraphs from the section above are now in `mcp-server/README.md`, `mcp-server/accountant/INSTRUCTIONS.md`, `mcp-server/ATTACH.md`, and `docs/ops/remove-import-batch.md`.
