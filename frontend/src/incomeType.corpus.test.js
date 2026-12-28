import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  NON_PAYROLL_PHRASES,
  NON_PAYROLL_TOKENS,
  PAYROLL_CATEGORIES,
  PAYROLL_PHRASES,
  PAYROLL_TOKENS,
  TRANSFER_TOKENS,
  suggestIncomeType,
} from "./incomeType.js";

const corpusPath = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../shared/fixtures/payroll_classification_corpus.json",
);
const corpus = JSON.parse(readFileSync(corpusPath, "utf8"));

test("the shared payroll corpus is versioned and covers every matching rule", () => {
  expect(corpus.version).toBe(1);
  const seen = Object.fromEntries(corpus.matching_rules.map((rule) => [rule, new Set()]));
  for (const row of corpus.cases) {
    for (const [rule, polarity] of Object.entries(row.covers || {})) {
      expect(seen[rule], `${row.id} covers unknown rule ${rule}`).toBeTruthy();
      expect(["positive", "negative"]).toContain(polarity);
      seen[rule].add(polarity);
    }
  }
  for (const rule of corpus.matching_rules) {
    expect([...seen[rule]].sort(), rule).toEqual(["negative", "positive"]);
  }
});

test("runtime matching constants match the shared payroll contract", () => {
  expect(PAYROLL_TOKENS).toEqual(corpus.contract.payroll_tokens);
  expect(PAYROLL_PHRASES).toEqual(corpus.contract.payroll_phrases);
  expect([...PAYROLL_CATEGORIES].sort()).toEqual([...corpus.contract.payroll_categories].sort());
  expect(NON_PAYROLL_TOKENS).toEqual(corpus.contract.non_payroll_tokens);
  expect(NON_PAYROLL_PHRASES).toEqual(corpus.contract.non_payroll_phrases);
  expect(TRANSFER_TOKENS).toEqual(corpus.contract.transfer_tokens);
  expect(Object.keys(corpus.contract_matching_rules).sort()).toEqual(Object.keys(corpus.contract).sort());
  const seen = Object.fromEntries(corpus.matching_rules.map((rule) => [rule, new Set()]));
  for (const row of corpus.cases) {
    for (const [rule, polarity] of Object.entries(row.covers || {})) {
      seen[rule].add(polarity);
    }
  }
  for (const [contractRule, matchingRules] of Object.entries(corpus.contract_matching_rules)) {
    expect(matchingRules.length, contractRule).toBeGreaterThan(0);
    for (const rule of matchingRules) {
      expect(corpus.matching_rules).toContain(rule);
      expect([...seen[rule]].sort(), `${contractRule}:${rule}`).toEqual(["negative", "positive"]);
    }
  }
});

test("suggestIncomeType matches the shared payroll corpus", () => {
  for (const row of corpus.cases) {
    if (row.js === false) {
      continue;
    }
    const actual = suggestIncomeType({
      amount: row.amount,
      payee: row.payee,
      category: row.category || "",
      transferAccountId: row.transfer_account_id,
    });
    expect(actual, row.id).toBe(row.expected_income_type);
  }
});
