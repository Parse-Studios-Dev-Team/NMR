# Langfuse model prices (local NMR)

Langfuse prices a generation when `usage_details` names a usage type that the
model definition prices. NMR writes:

- `input` and `prompt_tokens` — Ollama `prompt_eval_count`
- `output` and `completion_tokens` — Ollama `eval_count` (chat and warm only)

Embeddings (`nomic-embed-text`) send input tokens only. The model name on the
generation is the name Ollama returns, so swapping `qwen3:14b` for another
chat model, or `nomic-embed-text` for another embed model, shows up per call.

`scripts/register_langfuse_model_prices.py` registers $0 input and $0 output
prices for `qwen3:14b`, `nomic-embed-text`, and `minilm-l6-v2`. $0 keeps the
cost column at zero until you edit the definition in Langfuse. The script is
not run by tests or CI. Run it yourself against the NMR-V2 project when you
want the rows created:

```bash
NMRV2_LANGFUSE_PUBLIC_KEY=pk-lf-... NMRV2_LANGFUSE_SECRET_KEY=sk-lf-... \
  python3 scripts/register_langfuse_model_prices.py
```

`NMRV2_LANGFUSE_HOST` defaults to `http://127.0.0.1:3300`. Prices are USD per
token on a single default tier named Standard. Do not put key values in the
repo.
