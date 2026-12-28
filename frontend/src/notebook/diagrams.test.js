import { topics } from "./topics.js";
import { diagramForSlug, mcpDiagram } from "./diagrams.js";

const ACCENTS = new Set(["pink", "yellow", "teal", "navy"]);

const expectedBySlug = {
  overview: {
    caption: /Four screens stay the product/,
    why: /second dashboard/,
    distinctive: /no client-side running total/,
  },
  roles: {
    caption: /Automation is not a role/,
    why: /five household roles/,
    distinctive: /no second permission matrix/,
  },
  balance: {
    caption: /available is bank-like/,
    why: /current_balance/,
    distinctive: /does not change available/,
  },
  statements: {
    caption: /does not invent cash/,
    why: /overwrites a cache/,
    distinctive: /cannot record_statement/,
  },
  ledger: {
    caption: /Never parse dates from payee text/,
    why: /Banks post later/,
    distinctive: /never parse from the memo/,
  },
  projection: {
    caption: /Every point is projected/,
    why: /Budget Projection/,
    distinctive: /no second curve/,
  },
  scheduled: {
    caption: /The curve reads the rows/,
    why: /9\/3 dip is invisible/,
    distinctive: /cleared bank amount wins/,
  },
  envelopes: {
    caption: /do not share available/,
    why: /where is this month/,
    distinctive: /never overspent/,
  },
  import: {
    caption: /must not double cash/,
    why: /40-line statement/,
    distinctive: /max 100 entries/,
  },
  mcp: {
    caption: /HTTP wins/,
    why: /50-tool catalog/,
    distinctive: /no Plaid tools in MCP/,
  },
  "category-matching": {
    caption: /Never replay over categorized rows/,
    why: /overwrote splits/,
    distinctive: /does not replace rules/,
  },
  rag: {
    caption: /never answers available/,
    why: /Vote-only retrieval is not RAG/,
    distinctive: /wrote: false/,
  },
};

test("every notebook topic has a signed-recipe architecture diagram", () => {
  const slugs = topics.map((topic) => topic.slug);
  expect(slugs).toEqual(Object.keys(expectedBySlug));

  for (const topic of topics) {
    const diagram = diagramForSlug(topic.slug);
    expect(diagram, topic.slug).not.toBeNull();
    expect(diagram.flow.length).toBeGreaterThanOrEqual(3);
    expect(diagram.flow.length).toBeLessThanOrEqual(4);
    expect(diagram.examples).toHaveLength(2);
    expect(diagram.guardrails).toHaveLength(3);
    expect(diagram.caption).toBeTruthy();
    expect(diagram.why).toMatch(/^Why:/);

    for (const step of diagram.flow) {
      expect(ACCENTS.has(step.accent), `${topic.slug} flow ${step.title}`).toBe(true);
      expect(step.title).toBeTruthy();
      expect(step.text).toBeTruthy();
    }
    for (const example of diagram.examples) {
      expect(example.steps).toHaveLength(3);
      expect(ACCENTS.has(example.accent), `${topic.slug} example ${example.id}`).toBe(true);
    }
  }
});

test("mcp diagram copy stays the signed recipe", () => {
  expect(diagramForSlug("mcp")).toEqual(mcpDiagram);
  expect(mcpDiagram.flow.map((step) => step.title)).toEqual([
    "Agent",
    "MCP server",
    "HTTP API",
    "The books",
  ]);
});

test.each(Object.entries(expectedBySlug))(
  "%s diagram copy matches the topic invariants",
  (slug, expected) => {
    const diagram = diagramForSlug(slug);
    expect(diagram).not.toBeNull();
    expect(diagram.caption).toMatch(expected.caption);
    expect(diagram.why).toMatch(expected.why);
    const haystack = [
      diagram.caption,
      diagram.why,
      ...diagram.guardrails.map((item) => `${item.label} ${item.value}`),
      ...diagram.examples.flatMap((example) => example.steps),
    ].join(" ");
    expect(haystack).toMatch(expected.distinctive);
  },
);
