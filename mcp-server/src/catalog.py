"""One MCP catalog. list_tools and get_server_capabilities both read it."""

from __future__ import annotations

from typing import Any

from output_schemas import (
    GET_RECONCILIATION_OUTPUT,
    LIST_TRANSACTIONS_OUTPUT,
    PRIVACY_STATUS_OUTPUT,
    READ_BALANCES_OUTPUT,
    READ_MONTH_SUMMARY_OUTPUT,
    READ_TRANSACTIONS_OUTPUT,
    RECONCILE_STATEMENT_OUTPUT,
)

TOOL_CATALOG: list[dict[str, Any]] = [ {'name': 'get_server_capabilities',
  'description': 'List every tool this server registers. Same names and order as list_tools.',
  'inputSchema': {'type': 'object',
                   'description': 'No parameters.',
                   'properties': {},
                   'additionalProperties': False}},
 {'name': 'get_auth_status',
  'description': 'Report AGENT_SECRET session state.',
  'inputSchema': {'type': 'object',
                   'description': 'No parameters. Reads GET /api/auth/me.',
                   'properties': {},
                   'additionalProperties': False}},
 {'name': 'get_snapshot',
  'description': 'Account available/projected copied from GET /api/accounts/{id}/balance. '
                 'Pass account_id to read one household account. Business accounts are omitted.',
  'inputSchema': {'type': 'object',
                  'properties': {'as_of': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                 'account_id': {'type': 'integer',
                                                'description': 'When set, only this household account. Accounts outside the household allow list are omitted.'}}}},
 {'name': 'add_transactions',
  'description': 'Batch-import signed ledger rows via POST /api/ledger/batch. A row that matches '
                 'an existing cleared or in-flight bank row on posted_on or occurred_on, amount, '
                 'and normalized payee is skipped. Payee normalization ignores case, punctuation, '
                 'and extra whitespace. The response matched_existing count and matched_existing_ids '
                 'list those skips. Set allow_duplicates true to insert genuine repeats. Replay is '
                 'idempotent on import_key+client_id either way, unless the existing row is still '
                 'Processing and this copy has posted_on or a cleared status, which promotes it. '
                 'pending_transaction_id clears that Processing row. removed_pending_ids drops '
                 'pendings the bank removed.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'description': 'POST /api/ledger/batch. At most 100 entries per call.',
                  'required': ['account_id', 'import_key'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'import_key': {'type': 'string'},
                                 'default_status': {'type': 'string',
                                                    'enum': ['cleared', 'planned'],
                                                    'default': 'cleared'},
                                 'allow_duplicates': {'type': 'boolean',
                                                      'description': 'Insert rows even when posted_on or occurred_on, amount, and normalized payee match an existing row. Default false skips them.'},
                                 'entries': {'type': 'array',
                                             'maxItems': 100,
                                             'description': 'At most 100 entries per call.',
                                             'items': {'type': 'object',
                                                       'additionalProperties': False,
                                                       'required': ['client_id', 'amount'],
                                                       'properties': {'client_id': {'type': 'string'},
                                                                      'payee': {'type': 'string'},
                                                                      'amount': {'type': ['string', 'number'],
                                                                                 'description': 'Signed decimal. Negative = money out, positive = money in. Zero is rejected.'},
                                                                      'occurred_on': {'type': 'string',
                                                                                      'description': 'YYYY-MM-DD. Required unless the batch has exactly one entry.'},
                                                                      'posted_on': {'type': ['string', 'null'],
                                                                                    'description': 'YYYY-MM-DD, or null while the row is still pending.'},
                                                                      'memo': {'type': 'string'},
                                                                      'splits': {'type': 'array',
                                                                                 'items': {'type': 'object',
                                                                                           'additionalProperties': False,
                                                                                           'required': ['category', 'amount'],
                                                                                           'properties': {'category': {'type': 'string'},
                                                                                                          'amount': {'type': ['string', 'number'],
                                                                                                                     'description': 'Positive decimal. Split amounts must be positive and must sum to the absolute value of the parent amount.'}}}},
                                                                      'expense': {'type': 'boolean',
                                                                                  'description': 'When true, amount must be negative.'},
                                                                      'status': {'type': 'string',
                                                                                 'enum': ['planned', 'cleared']},
                                                                      'processing': {'type': 'boolean',
                                                                                     'description': 'Pending at the bank. Lists a planned, unposted row under Processing. A cleared status or posted_on stores false.'},
                                                                      'pending_transaction_id': {'type': 'string'},
                                                                      'removed': {'type': 'boolean'}}}},
                                 'removed_pending_ids': {'type': 'array',
                                                         'items': {'type': 'string'}}}}},
 {'name': 'get_transaction',
  'description': 'Read one ledger row by id. Does not prune, retire, or write embeddings.',
  'inputSchema': {'type': 'object', 'properties': {'id': {'type': ['string', 'integer']}}, 'required': ['id']}},
 {'name': 'apply_projection',
  'description': 'Retire fulfilled or inactive planned rows. dry_run defaults to true and only '
                 'reports what would be retired. Set dry_run false only after the user approves.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'}, 'dry_run': {'type': 'boolean'}},
                  'required': ['account_id']}},
 {'name': 'read_transactions',
  'description': 'Read ledger rows for one granted account. Does not prune planned rows, write '
                 'embeddings, or create budget months. Each row includes payee, signed amount, '
                 'occurred_on, posted_on, status (planned or cleared), and category. Set '
                 'uncategorized true to list rows with no category. The response includes '
                 'total. An owner page includes account_id, limit, offset, has_more, and exact '
                 'cents. A masked page omits account ids and paging fields, uses sealed '
                 'handles, and total is a count range. limit is capped at 100.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'},
                                 'from': {'type': 'string',
                                          'description': 'YYYY-MM-DD inclusive, occurred_on'},
                                 'to': {'type': 'string',
                                        'description': 'YYYY-MM-DD inclusive, occurred_on'},
                                 'uncategorized': {'type': 'boolean'},
                                 'limit': {'type': 'integer',
                                           'description': 'Page size. Values above 100 are capped at 100.'},
                                 'offset': {'type': 'integer'}},
                  'required': ['account_id']},
  'outputSchema': READ_TRANSACTIONS_OUTPUT},
 {'name': 'read_month_summary',
  'description': 'Posted income and category activity for one granted account and YYYY-MM. '
                 'Actuals are cleared rows whose occurred_on falls in that inclusive calendar '
                 'month. Each category amount is the signed net outflow (spent minus returned). '
                 'spent is cleared outflow and returned is cleared unlinked inflow in that '
                 'category. Planned unposted rows are planned_income and per-category planned, '
                 'and are not part of actuals or remaining. Linked transfers are not income and '
                 'are not category inflows. Uncategorized outflows use a null category. Each '
                 'category also has budgeted and remaining (budgeted minus spent) when that '
                 'budget month is already stored; otherwise those fields are null. '
                 'ready_to_assign, from_last_month, and to_next_month match the Budget page for '
                 'that month. ready_to_assign counts planned income; ready_to_assign_parts shows '
                 'the split and ready_to_assign_without_planned_income the cash-only figure. Does not open or update a budget month, prune planned rows, or '
                 'write embeddings.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'},
                                 'month': {'type': 'string', 'description': 'YYYY-MM'}},
                  'required': ['account_id', 'month']},
  'outputSchema': READ_MONTH_SUMMARY_OUTPUT},
 {'name': 'read_balances',
  'description': 'Available and projected balances for accounts this user can access, as of '
                 'YYYY-MM-DD (default today). Copies GET /api/accounts/balances, which uses the '
                 'same available() and projected() function as GET /api/accounts/{id}/balance. '
                 'Does not open or update budget months, prune planned rows, or write embeddings. '
                 'Requesting an account this user was not granted returns access denied. That '
                 'account is omitted from the list.',
  'inputSchema': {'type': 'object',
                  'properties': {'as_of': {'type': 'string',
                                           'description': 'YYYY-MM-DD. Default today.'},
                                 'account_id': {'type': 'integer',
                                                'description': 'One granted account. Omit to list '
                                                               'every granted account.'}}},
  'outputSchema': READ_BALANCES_OUTPUT},
 {'name': 'list_transactions',
  'description': 'List ledger rows. Each row includes [ID: N]. Default cap 50. '
                 'An owner page has exact cents and day-level dates. A masked page '
                 'uses handles, dollar ranges, and month-level dates.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'},
                                 'date_from': {'type': 'string'},
                                 'date_to': {'type': 'string'},
                                 'status': {'type': 'string'},
                                 'payee': {'type': 'string'},
                                 'category': {'type': 'string'},
                                 'limit': {'type': 'integer'}}},
  'outputSchema': LIST_TRANSACTIONS_OUTPUT},
 {'name': 'update_transaction',
  'description': 'Patch a ledger row by id. Same signed-amount and split rules as HTTP. '
                 'Set processing true to list a hand-entered planned row under Processing. '
                 'status cleared or posted_on clears that flag. source and import_key stay put.',
  'inputSchema': {'type': 'object',
                  'properties': {'id': {'type': ['string', 'integer']},
                                 'processing': {'type': 'boolean',
                                                'description': 'Pending at the bank. true lists the row under Processing while it is planned and unposted. false clears the flag. A cleared status or posted_on clears it even when this is true.'}},
                  'required': ['id'],
                  'additionalProperties': True}},
 {'name': 'delete_transaction',
  'description': 'Delete a ledger row. Requires confirm: true; ask the user first.',
  'inputSchema': {'type': 'object',
                  'properties': {'id': {'type': ['string', 'integer']}, 'confirm': {'type': 'boolean'}},
                  'required': ['id']}},
 {'name': 'remove_import_batch',
  'description': 'Preview or delete ledger rows for one account_id + import_key. Without confirm '
                 'this is a dry-run that prints counts. confirm: true deletes using the same '
                 'cascade as delete_transaction. Backup first (docs/ops/database-and-backups.md). '
                 'Optional occurred_on_to.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'},
                                 'import_key': {'type': 'string'},
                                 'occurred_on_to': {'type': 'string',
                                                    'description': 'YYYY-MM-DD inclusive upper '
                                                                   'bound'},
                                 'confirm': {'type': 'boolean'}},
                  'required': ['account_id', 'import_key']}},
 {'name': 'dismiss_duplicate_pair',
  'description': 'Persist (id_a, id_b) in dismissed_pairs so later duplicate warnings skip them.',
  'inputSchema': {'type': 'object',
                  'properties': {'id_a': {'type': ['string', 'integer']}, 'id_b': {'type': ['string', 'integer']}},
                  'required': ['id_a', 'id_b']}},
 {'name': 'assign_envelope',
  'description': 'Set assigned for a category/month via PUT /api/envelopes. Returns envelopes + '
                 'RTA.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'month', 'category', 'assigned'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'month': {'type': 'string', 'description': 'YYYY-MM'},
                                 'category': {'type': 'string'},
                                 'assigned': {'type': ['string', 'number'],
                                              'description': 'Amount assigned to this category for the month. Must be >= 0.'}}}},
 {'name': 'list_envelopes',
  'description': 'List envelopes and RTA for a month via GET /api/envelopes.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'}, 'month': {'type': 'string'}},
                  'required': ['account_id', 'month']}},
 {'name': 'list_envelope_history',
  'description': 'List append-only envelope assignment history via GET /api/envelopes/history.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'},
                                 'month': {'type': 'string'},
                                 'category': {'type': 'string'}},
                  'required': ['account_id', 'month']}},
 {'name': 'get_ready_to_assign',
  'description': 'Ready to Assign for a month. Same number as GET /api/envelopes and get_snapshot.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'}, 'month': {'type': 'string'}},
                  'required': ['account_id', 'month']}},
 {'name': 'close_month',
  'description': 'Close a budget month via POST /api/budget-months/close. Matches envelopes to '
                 'spent; Housing unused stays extra. Future months (after the current business '
                 'month) are rejected.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'}, 'month': {'type': 'string'}},
                  'required': ['account_id', 'month']}},
 {'name': 'upsert_scheduled',
  'description': 'Create or patch a scheduled template via HTTP. Omit id to create. Set id to patch. '
                 'Creating a debt already creates a monthly payment schedule for the minimum; '
                 'do not upsert a second schedule for that same card or loan payment.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'description': 'Omit id to create (account_id, payee, and amount required). Set id to patch that template.',
                  'anyOf': [{'required': ['account_id', 'payee', 'amount']},
                            {'required': ['id']}],
                  'properties': {'id': {'type': ['string', 'integer'],
                                        'description': 'When set, patch this template.'},
                                 'account_id': {'type': 'integer'},
                                 'payee': {'type': 'string'},
                                 'amount': {'type': ['string', 'number'],
                                            'description': 'Signed decimal. Negative = money out, positive = money in.'},
                                 'cadence': {'type': 'string',
                                             'enum': ['monthly', 'weekly', 'every_2_weeks'],
                                             'default': 'monthly'},
                                 'day_of_month': {'type': 'integer', 'description': '1-31 for a monthly cadence.'},
                                 'next_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                 'active': {'type': 'boolean'},
                                 'category': {'type': 'string'},
                                 'transfer_account_id': {'type': ['string', 'integer']},
                                 'debt_id': {'type': ['string', 'integer']},
                                 'is_estimate': {'type': 'boolean'},
                                 'bank_payee_alias': {'type': 'string'},
                                 'source_entry_id': {'type': ['string', 'integer'],
                                                     'description': 'Create only.'}}}},
 {'name': 'list_scheduled',
  'description': 'List scheduled templates via GET /api/scheduled.',
  'inputSchema': {'type': 'object', 'properties': {'account_id': {'type': 'integer'}}}},
 {'name': 'stop_scheduled',
  'description': 'Deactivate a template and delete unposted planned rows. Requires confirm: true. '
                 'Without confirm this call does not execute. HTTP DELETE /api/scheduled/{id} '
                 'without confirm=true is a dry-run preview; pass confirm=true to execute. '
                 'Cleared history stays.',
  'inputSchema': {'type': 'object',
                  'properties': {'id': {'type': ['string', 'integer']}, 'confirm': {'type': 'boolean'}},
                  'required': ['id']}},
 {'name': 'match_scheduled_occurrence',
  'description': 'Link one planned occurrence to the bank row that posted. The occurrence takes '
                 'that amount and date and is marked cleared. The bank row stays on the server and '
                 'stops counting, so later occurrences on the schedule are unchanged. '
                 'confirm: true is required. A masked session sends sealed ledger handles and '
                 'receives a verdict only. POST /api/scheduled/occurrences/match.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['occurrence_id', 'bank_entry_id', 'confirm'],
                  'properties': {'occurrence_id': {'type': ['string', 'integer']},
                                 'bank_entry_id': {'type': ['string', 'integer']},
                                 'override': {'type': 'boolean'},
                                 'confirm': {'type': 'boolean'}}}},
 {'name': 'skip_scheduled_occurrence',
  'description': 'Skip one planned occurrence so it leaves the forecast and the daily sweep does '
                 'not put it back. The row stays. The rest of the schedule is unchanged. '
                 'confirm: true is required. A masked session sends a sealed ledger handle and '
                 'receives a verdict only. POST /api/scheduled/occurrences/skip.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['occurrence_id', 'confirm'],
                  'properties': {'occurrence_id': {'type': ['string', 'integer']},
                                 'confirm': {'type': 'boolean'}}}},
 {'name': 'unmatch_scheduled_occurrence',
  'description': 'Undo one match and restore the occurrence and the bank row to the values '
                 'they had before the match. confirm: true is required. A masked session '
                 'sends a sealed ledger handle and receives a verdict only. '
                 'POST /api/scheduled/occurrences/unmatch.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['occurrence_id', 'confirm'],
                  'properties': {'occurrence_id': {'type': ['string', 'integer']},
                                 'confirm': {'type': 'boolean'}}}},
 {'name': 'unskip_scheduled_occurrence',
  'description': 'Put one skipped occurrence back on the forecast. A matched occurrence stays '
                 'matched. confirm: true is required. A masked session sends a sealed ledger '
                 'handle and receives a verdict only. POST /api/scheduled/occurrences/unskip.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['occurrence_id', 'confirm'],
                  'properties': {'occurrence_id': {'type': ['string', 'integer']},
                                 'confirm': {'type': 'boolean'}}}},
 {'name': 'list_categories',
  'description': 'List categories via GET /api/categories.',
  'inputSchema': {'type': 'object',
                   'description': 'No parameters.',
                   'properties': {},
                   'additionalProperties': False}},
 {'name': 'list_category_rules',
  'description': "List the current user's category rules via GET /api/category-rules. "
                 "Pass account_id to include that account's rules and global rules.",
  'inputSchema': {'type': 'object',
                   'additionalProperties': False,
                   'properties': {'account_id': {'type': 'integer',
                                                 'description': 'When set, return rules for this account plus global rules.'}}}},
 {'name': 'create_category_rule',
  'description': 'Create a category rule via POST /api/category-rules. account_id is required. '
                 'The rule applies only to that account. This tool does not default to the last '
                 'account written, and it does not copy the rule onto every account. Global rules '
                 'are an admin HTTP action (is_global true, no account_id) and this tool rejects them.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['match_text', 'category', 'account_id'],
                  'properties': {'match_text': {'type': 'string'},
                                 'match_type': {'type': 'string',
                                                'enum': ['contains', 'equals', 'starts_with'],
                                                'default': 'contains'},
                                 'category': {'type': 'string'},
                                 'amount_min': {'type': ['string', 'number'],
                                                'description': 'Optional magnitude compared with abs(amount).'},
                                 'amount_max': {'type': ['string', 'number'],
                                                'description': 'Optional magnitude compared with abs(amount).'},
                                 'direction': {'type': 'string',
                                               'enum': ['any', 'credit', 'debit'],
                                               'default': 'any',
                                               'description': 'any, credit (money in), or debit (money out).'},
                                 'priority': {'type': 'integer', 'default': 0},
                                 'enabled': {'type': 'boolean', 'default': True},
                                 'account_id': {'type': 'integer',
                                                'description': 'Account this rule applies to. Required.'},
                                 'is_global': {'type': 'boolean',
                                               'description': 'Explicit household-wide rule. Cannot be combined with account_id.'}}}},
 {'name': 'explain_category',
  'description': 'Explain which rule would categorize a payee + signed amount. Does not write.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'properties': {'payee': {'type': 'string'},
                                 'amount': {'type': 'string'},
                                 'account_id': {'type': 'integer',
                                                'description': "Explain using this account's rules plus explicit global rules."}},
                  'required': ['payee']}},
 {'name': 'apply_rules',
  'description': "Back-fill this account's category rules plus explicit global rules onto existing "
                 'rows. Uses the same priority as insert: higher priority wins, and an account rule '
                 'beats a global rule at the same priority. scope uncategorized (default) fills rows '
                 'with no category. scope all may replace a category a rule wrote earlier. A category '
                 'the owner set is never overridden. dry_run returns the counts and ids that would '
                 'change and writes nothing.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id'],
                  'properties': {'account_id': {'type': 'integer',
                                                'description': 'Account whose rows are updated. Other accounts are not touched.'},
                                 'scope': {'type': 'string',
                                           'enum': ['uncategorized', 'all'],
                                           'description': 'uncategorized fills blank rows. all also refreshes rule-written categories.'},
                                 'dry_run': {'type': 'boolean',
                                             'description': 'When true, return what would change and write nothing.'}}}},
 {'name': 'categorize_rows',
  'description': 'Set the category on up to 500 existing rows in one transaction. Every row must be '
                 'on an account the caller can write. Returns one result per row. A rejected call '
                 'includes status and detail and writes nothing.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['rows'],
                  'properties': {'rows': {'type': 'array',
                                          'maxItems': 500,
                                          'description': 'Rows to categorize. More than 500 is rejected.',
                                          'items': {'type': 'object',
                                                    'additionalProperties': False,
                                                    'required': ['id'],
                                                    'properties': {'id': {'type': ['string', 'integer'],
                                                                          'description': 'Ledger entry id.'},
                                                                   'category_id': {'type': 'integer',
                                                                                   'description': 'Category to assign. Send this or category.'},
                                                                   'category': {'type': 'string',
                                                                                'description': 'Category name. Created when it does not exist yet. Send this or category_id.'}}}}}}},
 {'name': 'suggest_category',
  'description': "Retrieve similar categorized rows and this month's envelope remaining, then "
                 'suggest a category. Does not write.',
  'inputSchema': {'type': 'object',
                  'properties': {'payee': {'type': 'string'}, 'amount': {'type': 'string'}},
                  'required': ['payee', 'amount']}},
 {'name': 'suggest_month_plan',
  'description': "Suggest next month's envelopes from last month's assignment history, or current "
                 'envelopes when history is empty. Does not write.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'}, 'month': {'type': 'string'}},
                  'required': ['account_id', 'month']}},
 {'name': 'merge_categories',
  'description': 'Merge source into target. Reassigns splits, envelopes, and scheduled rows.',
  'inputSchema': {'type': 'object',
                  'properties': {'source': {'type': 'string'}, 'target': {'type': 'string'}},
                  'required': ['source', 'target']}},
 {'name': 'record_statement',
  'description': 'Record a statement document via POST /api/statements. Does not invent ledger '
                 'rows or overwrite available().',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'period_end', 'ending_balance'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'period_end': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                 'ending_balance': {'type': ['string', 'number'],
                                                    'description': 'Statement ending balance as a decimal.'},
                                 'import_key': {'type': 'string'}}}},
 {'name': 'get_reconciliation',
  'description': 'Trace available as statement ending_balance plus cleared rows after period_end. '
                 'In-period cleared rows are already in the ending and are listed, not added. '
                 'Planned rows are not included. Gap is that trace minus the ledger cleared '
                 'balance (prior statement ending plus cleared rows after it). Gap ≠ 0 means an '
                 'in-period cleared row is missing or doubled; fix rows, not the statement number.',
  'inputSchema': {'type': 'object',
                  'properties': {'account_id': {'type': 'integer'},
                                 'period_end': {'type': 'string'}},
                  'required': ['account_id', 'period_end']},
  'outputSchema': GET_RECONCILIATION_OUTPUT},
 {'name': 'create_client_account',
  'description': 'Create a checking, savings, or cash account for the calling user. '
                 'opening_balance and opening_date are optional and must be sent together. '
                 'Omit both to create the account with no statement; record the statement '
                 'afterwards. Sending only one of the pair is rejected with a detail message. '
                 'The same name for this user returns that account and does not overwrite an '
                 'opening statement. Does not call a bank.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['name', 'type'],
                  'properties': {'name': {'type': 'string',
                                          'description': 'Account name. Repeat calls with the same name return the existing account.'},
                                 'type': {'type': 'string',
                                          'enum': ['checking', 'savings', 'cash']},
                                 'opening_balance': {'type': ['string', 'number'],
                                                     'description': 'Optional. Opening statement ending balance. Send with opening_date, or omit both.'},
                                 'opening_date': {'type': 'string',
                                                  'description': 'Optional YYYY-MM-DD. Statement period_end for opening_balance. Send with opening_balance, or omit both.'}}}},
 {'name': 'import_bank_feed',
  'description': 'Import a bank-feed file the owner already has into one granted account. '
                 'format csv keeps NMR signs (negative = out, positive = in). '
                 'format plaid_json flips Plaid amounts (Plaid positive = outflow). '
                 'Writes in internal chunks of 100. Returns created, skipped, errors, and '
                 'matched_existing counts. Does not call a bank. matched_existing counts rows '
                 'already on the account with the same posted or occurred date, amount, and '
                 'normalized payee. Replay of the same import_key and client_id is skipped, '
                 'not counted as matched_existing.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'format', 'content'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'format': {'type': 'string',
                                            'enum': ['csv', 'plaid_json'],
                                            'description': 'csv: NMR signed amount, or debit/credit columns. plaid_json: a Plaid transactions export. Positive Plaid amounts are flipped.'},
                                 'content': {'type': 'string',
                                             'description': 'The file text. csv or plaid_json. Not a bank URL.'},
                                 'import_key': {'type': 'string',
                                                'description': 'Idempotency key for the file. Defaults to bank-feed.'}}}},
 {'name': 'export_month_package',
  'description': "Build one month's accountant package for a granted account. Wraps the signed "
                 'export and adds income and expense by category (signed net), the bank tie-out '
                 '(books, statement ending balance, and gap), refunds and chargebacks (spent, '
                 'returned, net), owner draws, uncategorized rows still open, and 1099 candidate '
                 'vendors. 1099 candidates are payees paid at least 600.00 in the year to date '
                 'through that month, summed from ledger rows. Card processors, transfers, and '
                 'owner draws are excluded. Does not email.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'month'],
                  'properties': {'account_id': {'type': 'integer', 'description': 'Granted account id'},
                                 'month': {'type': 'string', 'description': 'Calendar month YYYY-MM'}}}},
 {'name': 'send_package_to_accountant',
  'description': 'Queue the month package for the accountant contact on file (name and email). '
                 'NMR does not email anyone. This writes one outbox row with status queued. '
                 'A human or ops step delivers it. There is no send from this tool.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'month'],
                  'properties': {'account_id': {'type': 'integer', 'description': 'Granted account id'},
                                 'month': {'type': 'string', 'description': 'Calendar month YYYY-MM'}}}},
 {'name': 'answer_cpa_followup',
  'description': 'Answer one CPA follow-up with the total and the supporting ledger rows. '
                 'question_type is 1099_vendors (year to date through period), refunds_net, '
                 'or owner_draws. period is YYYY-MM. Does not email and does not write.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'question_type', 'period'],
                  'properties': {'account_id': {'type': 'integer', 'description': 'Granted account id'},
                                 'question_type': {'type': 'string',
                                                   'enum': ['1099_vendors', 'refunds_net', 'owner_draws'],
                                                   'description': 'Which follow-up to answer'},
                                 'period': {'type': 'string', 'description': 'Calendar month YYYY-MM'}}}},
 {'name': 'forecast_what_if',
  'description': 'Read-only what-if forecast through horizon_date. '
                 'Each item is a one-off (cadence once) or a recurring amount (weekly, '
                 'every_2_weeks, monthly) with a start date. Returns the baseline projected '
                 'balance, the what-if projected balance, the lowest point and its date, and a '
                 'short spoken answer. Personal mode allows the owner and the bootstrap admin, '
                 'including that owner agent. Customer mode and every other role stay refused. '
                 'Writes nothing: no ledger, scheduled, or projection rows. Items and saved '
                 'schedules are expanded in memory through horizon_date, past the 31-day '
                 'materialization horizon.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'horizon_date', 'items'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'horizon_date': {'type': 'string',
                                                  'format': 'date',
                                                  'description': 'YYYY-MM-DD. Projection date to answer, for example year end.'},
                                 'items': {'type': 'array',
                                           'minItems': 1,
                                           'items': {'type': 'object',
                                                     'additionalProperties': False,
                                                     'required': ['amount', 'start'],
                                                     'properties': {'amount': {'type': 'string',
                                                                               'description': 'Signed decimal. Negative is money out.'},
                                                                    'start': {'type': 'string',
                                                                              'format': 'date',
                                                                              'description': 'YYYY-MM-DD first occurrence.'},
                                                                    'cadence': {'type': 'string',
                                                                                'enum': ['once', 'weekly', 'every_2_weeks', 'monthly'],
                                                                                'description': 'once is a single amount on start. Default once.'},
                                                                    'payee': {'type': 'string',
                                                                              'description': 'Label stored with the item. The spoken answer does not repeat it.'}}}}}},
  'outputSchema': {'type': 'object',
                   'additionalProperties': False,
                   'required': ['account_id', 'horizon_date', 'baseline_projected', 'what_if_projected', 'low_point', 'answer'],
                   'properties': {'account_id': {'type': 'integer'},
                                  'horizon_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                  'baseline_projected': {'type': 'string',
                                                         'description': 'Projected balance at horizon_date without the items.'},
                                  'what_if_projected': {'type': 'string',
                                                        'description': 'Projected balance at horizon_date with the items.'},
                                  'low_point': {'type': 'object',
                                                'additionalProperties': False,
                                                'required': ['date', 'projected'],
                                                'properties': {'date': {'type': 'string'},
                                                               'projected': {'type': 'string'}}},
                                  'answer': {'type': 'string',
                                             'description': 'At most two sentences for voice. Dollar ranges, no payee names, no exact cents.'}}}},
 {'name': 'forward_runway',
  'description': 'Read-only forward cash walk from today through horizon_days (default 90), '
                 'by week or pay_period. Uses the same projected series and low point as the '
                 'chart, then labels each period CALM, TIGHT, or SHORT against the $50 floor. '
                 'Returns the first date below the floor. Writes nothing. Dollar amounts in '
                 'this tool are ranges for every caller. Category names are masked outside an '
                 'owner session. Payees and row ids are omitted.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id'],
                  'properties': {'account_id': {'type': 'integer',
                                                'description': 'Granted account id'},
                                 'horizon_days': {'type': 'integer',
                                                  'description': 'Days ahead from today. Default 90. Max 365.'},
                                 'step': {'type': 'string',
                                          'enum': ['week', 'pay_period'],
                                          'description': 'Bucket the walk by week or by paycheck. Default week.'},
                                 'goal_date': {'type': 'string',
                                               'format': 'date',
                                               'description': 'Survive-until date YYYY-MM-DD. Returns the gap to close and the peak-gap date. Read-only.'}}}},
 {'name': 'privacy_status',
  'description': 'Sourced privacy facts for this install: login, network exposure, encryption in '
                 'transit, database at rest, backups, staff access, AI providers, and deletion. '
                 'Each fact has topic, status (yes, no, partial, or unknown), a plain-English '
                 'statement, and a source. yes means the protection holds. Quote the statements. '
                 'Do not strengthen them.',
  'inputSchema': {'type': 'object',
                  'properties': {},
                  'additionalProperties': False,
                  'description': 'No arguments. Reads sourced privacy facts for this install.'},
  'outputSchema': PRIVACY_STATUS_OUTPUT},
 {'name': 'ask_owner',
  'description': 'List uncategorized rows that have no confident category suggestion, and the '
                 'question to ask the owner. A Zelle or check payee is asked as contractor or '
                 'not. Writes nothing and does not file a category.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'month': {'type': 'string',
                                           'description': 'Optional YYYY-MM filter.'}}}},
 {'name': 'apply_owner_answers',
  'description': 'File the owner\'s category answers for many rows in one categorize_rows call. '
                 'Each answer is an id plus a category name or category_id. Does not guess.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['answers'],
                  'properties': {'answers': {'type': 'array',
                                             'items': {'type': 'object',
                                                       'additionalProperties': False,
                                                       'required': ['id'],
                                                       'properties': {'id': {'type': ['string', 'integer']},
                                                                      'category': {'type': 'string'},
                                                                      'category_id': {'type': 'integer'}}}}}}},
 {'name': 'budget_guard_rebalance',
  'description': 'Dry-run Budget Guard envelope moves, or apply a stored proposal by id. '
                 'Cuts Nicotine, Dining, Entertainment, Personal, Conveniences, Subscriptions, '
                 'then Groceries. Keeps a $50 remaining floor, and Groceries keeps $25 per '
                 'remaining week. Never cuts Medication or Utilities. Apply refuses when the '
                 'ledger changed since the dry run. Envelope assignments only. '
                 'POST /api/budget-guard/rebalance and POST /api/budget-guard/apply.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'properties': {'account_id': {'type': 'integer'},
                                 'month': {'type': 'string', 'description': 'YYYY-MM. Default is the current month.'},
                                 'proposal_id': {'type': ['string', 'integer'],
                                                 'description': 'Apply this dry-run proposal. Omit to dry-run.'}}}},
 {'name': 'morning_snapshot',
  'description': 'Masked morning read for any non-owner session, including an agent. '
                 'Returns dollar ranges and statuses. Category names are Category-N tokens '
                 'that do not contain the name. The envelope list is a fixed window of '
                 'identical slots with opaque handles, and the envelope count is a range. '
                 'Exact cents and real names are returned only to an owner password session '
                 'on GET /api/accounts/{account_id}/morning-snapshot. Writes nothing.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id'],
                  'properties': {'account_id': {'type': 'integer'}}}},
 {'name': 'clear_posted',
  'description': 'Owner password session only. For each posted bank line, clear the single '
                 'processing row with the same payee and an exact amount inside a -3/+8 day '
                 'window, and set posted_on. Any other session is refused. '
                 'POST /api/ledger/clear-posted. Does not create, delete, or move money.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'items'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'items': {'type': 'array',
                                           'items': {'type': 'object',
                                                     'additionalProperties': False,
                                                     'required': ['date', 'amount', 'payee', 'status'],
                                                     'properties': {'date': {'type': 'string',
                                                                             'description': 'YYYY-MM-DD'},
                                                                    'amount': {'type': ['string', 'number'],
                                                                               'description': 'Signed decimal. Negative = money out.'},
                                                                    'payee': {'type': 'string'},
                                                                    'status': {'type': 'string',
                                                                               'enum': ['pending', 'posted']}}}}}}},
 {'name': 'reconcile_statement',
  'description': 'Match statement lines to the ledger and store the run. Exact cents stay on '
                 'the server. MCP sends the caller token and does not decide who may reconcile. '
                 'A masked success is verdicts, count ranges (lowest '
                 'band 0-5), amount ranges, and sealed line handles. A refusal is one closed 403. People resolve unmatched '
                 'lines in the NMR app. Every other masked session is refused. An owner '
                 'password session receives the stored run. Does not change ledger rows. '
                 'POST /api/statements/reconcile. A masked result uses month dates (YYYY-MM), '
                 'count ranges whose lowest band is 0-5, amount ranges, and sealed line handles.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['account_id', 'period_start', 'period_end', 'opening_balance',
                               'closing_balance', 'statement'],
                  'properties': {'account_id': {'type': 'integer'},
                                 'period_start': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                 'period_end': {'type': 'string', 'description': 'YYYY-MM-DD'},
                                 'opening_balance': {'type': ['string', 'number']},
                                 'closing_balance': {'type': ['string', 'number']},
                                 'statement': {'type': 'string',
                                               'description': 'CSV with date, amount, and payee, or one transaction per line.'}}},
  'outputSchema': RECONCILE_STATEMENT_OUTPUT},
 {'name': 'voice_query',
  'description': 'Read-only spoken answer for one account. With what_if, or a question that '
                 'names a hypothetical amount, a personal-mode owner (including the bootstrap '
                 'admin) uses the forecast what-if route and returns its answer. Customer mode '
                 'and every other role are refused for that question. Without a caller-chosen '
                 'amount, reads the available balance and says that number. Writes nothing.',
  'inputSchema': {'type': 'object',
                  'additionalProperties': False,
                  'required': ['question', 'account_id'],
                  'properties': {'question': {'type': 'string'},
                                 'account_id': {'type': 'integer'},
                                 'horizon': {'type': 'string', 'description': 'YYYY-MM-DD for what_if. Default is not assumed to be a write.'},
                                 'what_if': {'type': 'array',
                                             'items': {'type': 'object',
                                                       'additionalProperties': False,
                                                       'required': ['amount', 'start'],
                                                       'properties': {'amount': {'type': 'string'},
                                                                      'start': {'type': 'string'},
                                                                      'cadence': {'type': 'string'},
                                                                      'payee': {'type': 'string'}}}}}}}
]

REGISTERED_TOOLS = [spec["name"] for spec in TOOL_CATALOG]
REGISTERED_TOOLS.append("send_feedback")

FORBIDDEN_TOOLS = {
    "plaid_link",
    "plaid_sync",
    "sync_plaid",
    "sync_plaid_transactions",
    "link_plaid",
    "link_plaid_account",
    "calibrate_account_balance",
    "set_balance_checkpoint",
    "recalculate_account_balance",
    "csv_import",
    "import_csv",
}
