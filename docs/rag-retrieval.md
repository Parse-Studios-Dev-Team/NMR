# NMR retrieval (real vectors) — feature/nmr-rag-real-retrieval

Answers the deep review (2026-10-20) item "RAG is not semantic RAG today".

## Path
1. `embeddings.embed_texts` — provider interface (`NMR_EMBEDDING_PROVIDER`):
   `remote` (our self-hosted TEI, target design) · `local-dev` (sentence-transformers
   MiniLM from `.models/`, synthetic tests only, refused in production) · `hash`
   (legacy, labelled "Keyword lookup" in the UI) · `off`.
   Remote hosts of outside AI providers (do-ai.run, openai, x.ai, HF, …) are refused.
2. Every vector is stored with a `model` tag (`ledger_embeddings.model`, additive
   `ALTER … ADD COLUMN IF NOT EXISTS`). Rows from another model are never compared;
   `POST /api/rag/reindex` re-embeds them.
3. `vector_index.search` — per-(user, model) FAISS `IndexFlatIP` (cosine on
   normalised vectors), cached and rebuilt only when that user's embeddings change.
   Postgres is stock `postgres:15` (no pgvector) and containers may not be changed,
   so FAISS was used; pgvector HNSW is a drop-in later. On the Mac with
   `local-dev`, numpy is used (torch+faiss OpenMP clash on macOS).
4. Candidates = top-k (max(20, 4×limit)) vector hits ∪ exact-payee SQL rows, then
   `rank_candidates`: exact payee always first, then
   `cos + 0.35·token_overlap + 0.15·same_direction + 0.10·amount_closeness`.
5. Grounding unchanged: answers must cite retrieved row ids and use a category
   present in the evidence (`grounded_response`).

## Where NMR uses it
* Ledger: uncategorized rows carry `suggestion` (+ `retrieval` provider/model/index);
  the Ledger page shows "Similar past rows (minilm-l6-v2) · cites N past rows" or
  "Keyword lookup".
* Reconciliation: `GET` reconciliation payload has `category_suggestions` for
  uncategorized cleared rows (read-only, cited).
* `POST /api/rag/suggest` returns `retrieval`; `GET /api/rag/status`; `POST /api/rag/reindex`.
* RAG log (if `NMR_RAG_LOG_PATH` set) now masks payee/amount/prompt previews.

## Eval (synthetic, `python -m app.eval.retrieval_eval`)
168 history rows / 78 queries (59 bank-feed spellings of known merchants, 19 unseen
merchants of known categories). Hit = retrieved row has the right category.

| | R@1 | R@3 | R@5 | R@10 | MRR@10 |
|---|---|---|---|---|---|
| before: hash, full scan, legacy sort | 0.551 | 0.731 | 0.795 | 0.885 | 0.661 |
| hash + new index + rerank | 0.641 | 0.795 | 0.808 | 0.859 | 0.716 |
| **after: MiniLM + index + rerank** | **0.744** | **0.846** | **0.872** | **0.923** | **0.801** |
| after, feed-spelling variants only | 0.915 | 0.932 | 0.949 | 1.000 | 0.933 |
| before, variants only | 0.627 | 0.847 | 0.898 | 0.932 | 0.747 |
| after, unseen merchants only | 0.211 | 0.579 | 0.632 | 0.684 | 0.389 |
| before, unseen merchants only | 0.316 | 0.368 | 0.474 | 0.737 | 0.395 |

Unseen-merchant R@1 is worse than before (small n=19); the reranker's amount term
probably dominates when no merchant tokens match. Tune before relying on it.
