// Honest label for where a category suggestion came from (NMR RAG).
// "Similar past rows" only when retrieval is a real embedding model; the hash
// fallback is a keyword lookup and must not be called semantic.
export function suggestionSourceLabel(suggestion) {
  if (!suggestion?.ok) {
    return "";
  }
  if (suggestion.rag_path === "debt_rule") {
    return "Debt rule";
  }
  const retrieval = suggestion.retrieval || {};
  const cited = (suggestion.citation_ids || []).length;
  const rows = cited === 1 ? "1 past row" : `${cited} past rows`;
  const base = retrieval.semantic ? `Similar past rows (${retrieval.model})` : "Keyword lookup";
  return cited ? `${base} · cites ${rows}` : base;
}
