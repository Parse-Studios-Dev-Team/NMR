import { describe, expect, it } from "vitest";
import { suggestionSourceLabel } from "./suggestionSource.js";

describe("suggestionSourceLabel", () => {
  it("is empty without an ok suggestion", () => {
    expect(suggestionSourceLabel(null)).toBe("");
    expect(suggestionSourceLabel({ ok: false })).toBe("");
  });
  it("names the embedding model only when retrieval is semantic", () => {
    const s = { ok: true, citation_ids: [4, 9], retrieval: { semantic: true, model: "minilm-l6-v2" } };
    expect(suggestionSourceLabel(s)).toBe("Similar past rows (minilm-l6-v2) · cites 2 past rows");
  });
  it("calls the hash fallback a keyword lookup", () => {
    const s = { ok: true, citation_ids: [4], retrieval: { semantic: false, model: "hash-v0" } };
    expect(suggestionSourceLabel(s)).toBe("Keyword lookup · cites 1 past row");
  });
  it("labels the debt rule", () => {
    expect(suggestionSourceLabel({ ok: true, rag_path: "debt_rule", citation_ids: [] })).toBe("Debt rule");
  });
});
