"""Retrieval eval on SYNTHETIC ledger data (no client data, no DB).

    NMR_EMBEDDING_PROVIDER=local-dev python -m app.eval.retrieval_eval

Builds a fake history of categorized rows whose payees are written the way bank
feeds write them (SQ *, PAYPAL *, store numbers, .COM, abbreviations), then
queries with held-out spellings of the same merchants plus unseen merchants of a
known category. A hit is a retrieved row with the query's category.

Compares:
  before  = legacy path: hash vectors, full scan, sort (exact, sign, -cos)
  hash+rr = hash vectors through the new index + rerank (isolates the rerank)
  after   = active provider (MiniLM) through the new index + rerank
"""

from __future__ import annotations

import json
import os
import random
import sys
from decimal import Decimal

from app.domain import embeddings as emb
from app.domain import vector_index
from app.domain.rag import rank_candidates

KS = (1, 3, 5, 10)

# merchant -> (category, typical amount)
MERCHANTS = {
    "Blue Bottle Coffee": ("Dining", 6.5), "Starbucks": ("Dining", 7.25), "Chipotle Mexican Grill": ("Dining", 13.9),
    "Sweetgreen": ("Dining", 15.4), "Dunkin Donuts": ("Dining", 5.1), "Panera Bread": ("Dining", 12.2),
    "Whole Foods Market": ("Groceries", 84.0), "Trader Joes": ("Groceries", 61.3), "Kroger": ("Groceries", 92.7),
    "Publix Super Market": ("Groceries", 74.1), "Aldi": ("Groceries", 48.9), "Wegmans": ("Groceries", 101.5),
    "Shell Oil": ("Gas", 46.0), "Exxon Mobil": ("Gas", 52.3), "Chevron": ("Gas", 49.8), "Wawa Fuel": ("Gas", 41.2),
    "Netflix": ("Subscriptions", 15.49), "Spotify USA": ("Subscriptions", 10.99), "Hulu": ("Subscriptions", 17.99),
    "Apple iCloud Storage": ("Subscriptions", 2.99), "Adobe Creative Cloud": ("Software", 59.99),
    "GitHub": ("Software", 4.0), "Google Workspace": ("Software", 14.0), "Dropbox": ("Software", 11.99),
    "Duke Energy": ("Utilities", 142.0), "Comcast Xfinity": ("Utilities", 89.0), "Verizon Wireless": ("Utilities", 76.0),
    "City Water Dept": ("Utilities", 54.0), "CVS Pharmacy": ("Health", 23.4), "Walgreens": ("Health", 18.7),
    "Planet Fitness": ("Health", 24.99), "Uber Trip": ("Transport", 21.3), "Lyft Ride": ("Transport", 18.4),
    "Delta Air Lines": ("Travel", 312.0), "Marriott Hotels": ("Travel", 229.0), "Airbnb": ("Travel", 410.0),
    "Home Depot": ("Home", 67.0), "Lowes Home Improvement": ("Home", 88.0), "IKEA": ("Home", 143.0),
    "Amazon Marketplace": ("Shopping", 38.0), "Target": ("Shopping", 56.0), "Best Buy": ("Shopping", 199.0),
}
# unseen merchants (not in history) whose category IS in history: tests semantics, not spelling
UNSEEN = {
    "Peets Coffee": "Dining", "Shake Shack": "Dining", "Safeway": "Groceries", "Food Lion": "Groceries",
    "BP Gas Station": "Gas", "Sunoco": "Gas", "Disney Plus": "Subscriptions", "YouTube Premium": "Subscriptions",
    "Slack Technologies": "Software", "Atlassian Jira": "Software", "Georgia Power": "Utilities",
    "AT&T Mobility": "Utilities", "Rite Aid Pharmacy": "Health", "LA Fitness": "Health", "Yellow Cab": "Transport",
    "United Airlines": "Travel", "Hilton Hotels": "Travel", "Ace Hardware": "Home", "Walmart Supercenter": "Shopping",
}


def _feed_style(name: str, rng: random.Random) -> str:
    up = name.upper()
    short = up.split()[0]
    styles = [
        lambda: f"SQ *{up}",
        lambda: f"{up} #{rng.randint(100, 9999)}",
        lambda: f"PAYPAL *{short}",
        lambda: f"{short}.COM {rng.randint(100, 999)}",
        lambda: f"POS DEBIT {up[:16]}",
        lambda: f"{name} {rng.choice(['ATLANTA GA', 'NEW YORK NY', 'DURHAM NC'])}",
        lambda: f"TST* {up[:12]}",
        lambda: name,
    ]
    return rng.choice(styles)()


def build_dataset(seed: int = 7):
    rng = random.Random(seed)
    history = []
    next_id = 1
    for name, (category, amount) in MERCHANTS.items():
        for _ in range(4):
            payee = _feed_style(name, rng)
            amt = Decimal(str(round(-amount * rng.uniform(0.7, 1.3), 2)))
            history.append({"id": next_id, "payee": payee, "amount": amt, "category": category})
            next_id += 1
    queries = []
    for name, (category, amount) in MERCHANTS.items():
        seen = {row["payee"] for row in history}
        for _ in range(2):
            q = _feed_style(name, rng)
            if q not in seen:
                queries.append({"payee": q, "amount": Decimal(str(-amount)), "category": category, "kind": "variant"})
    for name, category in UNSEEN.items():
        queries.append({"payee": _feed_style(name, rng), "amount": Decimal("-30.00"), "category": category, "kind": "unseen"})
    return history, queries


def _legacy_rank(history, vectors, qvec, payee, amount, limit):
    key = payee.strip().casefold()
    ranked = []
    for row, vec in zip(history, vectors):
        exact = 0 if row["payee"].strip().casefold() == key else 1
        sign = 0 if (row["amount"] > 0) == (amount > 0) else 1
        ranked.append((exact, sign, -emb.cosine(qvec, vec), row))
    ranked.sort(key=lambda item: item[:3])
    return [row for *_r, row in ranked[:limit]]


def _new_rank(index, by_id, qvec, payee, amount, limit):
    hits = vector_index.search_index(index, qvec, max(20, limit * 4))
    cands = [{**by_id[i], "cos": c} for i, c in hits]
    for row in by_id.values():  # exact-payee union, like the SQL side
        if row["payee"].strip().casefold() == payee.strip().casefold() and row["id"] not in dict(hits):
            cands.append({**row, "cos": 0.0})
    return rank_candidates(cands, payee, amount, limit)


def _metrics(results, queries):
    out = {}
    for k in KS:
        out[f"recall@{k}"] = round(sum(any(r["category"] == q["category"] for r in res[:k]) for res, q in zip(results, queries)) / len(queries), 3)
    out["top1_acc"] = out["recall@1"]
    rr = []
    for res, q in zip(results, queries):
        rank = next((i + 1 for i, r in enumerate(res) if r["category"] == q["category"]), None)
        rr.append(1 / rank if rank else 0.0)
    out["mrr@10"] = round(sum(rr) / len(rr), 3)
    return out


def _embed(provider, texts):
    old = os.environ.get("NMR_EMBEDDING_PROVIDER")
    os.environ["NMR_EMBEDDING_PROVIDER"] = provider
    try:
        return emb.embed_texts(texts)
    finally:
        if old is None:
            os.environ.pop("NMR_EMBEDDING_PROVIDER", None)
        else:
            os.environ["NMR_EMBEDDING_PROVIDER"] = old


def run(provider: str | None = None) -> dict:
    provider = provider or os.environ.get("NMR_EMBEDDING_PROVIDER") or "local-dev"
    history, queries = build_dataset()
    htexts = [emb.build_embedding_text(r["payee"], r["amount"]) for r in history]
    qtexts = [emb.build_embedding_text(q["payee"], q["amount"]) for q in queries]
    by_id = {r["id"]: r for r in history}
    report = {"history_rows": len(history), "queries": len(queries),
              "variant_queries": sum(q["kind"] == "variant" for q in queries),
              "unseen_merchant_queries": sum(q["kind"] == "unseen" for q in queries)}
    hv, hq = _embed("hash", htexts), _embed("hash", qtexts)
    report["before_hash_legacy"] = _metrics([_legacy_rank(history, hv, qv, q["payee"], q["amount"], 10) for qv, q in zip(hq, queries)], queries)
    hidx = vector_index.build_index([r["id"] for r in history], hv)
    report["hash_index_rerank"] = _metrics([_new_rank(hidx, by_id, qv, q["payee"], q["amount"], 10) for qv, q in zip(hq, queries)], queries)
    mv, mq = _embed(provider, htexts), _embed(provider, qtexts)
    midx = vector_index.build_index([r["id"] for r in history], mv)
    after = [_new_rank(midx, by_id, qv, q["payee"], q["amount"], 10) for qv, q in zip(mq, queries)]
    report[f"after_{provider}_index_rerank"] = _metrics(after, queries)
    for kind in ("variant", "unseen"):
        sel = [i for i, q in enumerate(queries) if q["kind"] == kind]
        report[f"after_{kind}"] = _metrics([after[i] for i in sel], [queries[i] for i in sel])
        report[f"before_{kind}"] = _metrics(
            [_legacy_rank(history, hv, hq[i], queries[i]["payee"], queries[i]["amount"], 10) for i in sel], [queries[i] for i in sel])
    report["index_backend"] = vector_index.backend_name()
    return report


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1] if len(sys.argv) > 1 else None), indent=2))
