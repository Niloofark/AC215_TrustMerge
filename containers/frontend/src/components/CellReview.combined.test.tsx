import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Cell } from "../api/client";
import { CellReview } from "./CellReview";

const SMITH = '["Samuel Smith (watchmaker)"]';
const COMBINED = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]';

// Smiths Group: fusion combines DBpedia's and FullContact's founders, as in the validation gold.
const smiths: Cell = {
  cell_id: "smiths.keypeople",
  entity_key: "smiths",
  cluster_id: "c9",
  entity_name: "Smiths Group",
  attribute: "keypeople",
  fused_value: COMBINED,
  confidence: 0.25,
  confidence_source: "agreement",
  support: 0,
  n_sources: 2,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: COMBINED,
  evidence: "0 of 2 sources agree with the selected value.",
  options: [
    { value: COMBINED, sources: ["dbpedia", "fullcontact"], record_ids: ["d9", "f9"], support: 0, share: 0, score: null, is_selected: true },
    { value: SMITH, sources: ["dbpedia"], record_ids: ["d9"], support: 1, share: 0.5, score: null, is_selected: false },
  ],
  candidates: [],
  decision: null,
};

describe("CellReview combined key people", () => {
  it("shows the combined sources with no share, and keeps the share of a single source's list", () => {
    const html = renderToStaticMarkup(
      <CellReview cell={smiths} attributeTitle="Key People" sourceOrder={["dbpedia", "fullcontact"]} threshold={0.75} saving={false} onDecide={() => {}} />,
    );
    expect(html).toContain("combines dbpedia, fullcontact");
    expect(html).toContain('title="No source gives this list whole">–</span>');
    expect(html).not.toContain(">1.00<");
    expect(html).toContain('title="1 of 2 sources">0.50</span>');
  });
});
