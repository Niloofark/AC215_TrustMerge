import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Cell } from "../api/client";
import { CellReview } from "./CellReview";

const cell: Cell = {
  cell_id: "acme.name",
  entity_key: "acme",
  cluster_id: "c_acme",
  entity_name: "Acme",
  attribute: "name",
  fused_value: "Acme",
  confidence: 0.3333,
  confidence_source: "agreement",
  support: 1,
  n_sources: 3,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: "Acme",
  evidence: "1 of 3 sources agree with the selected value.",
  options: [{ value: "Acme", sources: ["forbes"], record_ids: ["r1"], support: 1, share: 1, score: null, is_selected: true }],
  candidates: [{ record_id: "r1", source: "forbes", value: "Acme", score: null }],
  decision: null,
};

function render(threshold: number | null | undefined) {
  return renderToStaticMarkup(
    <CellReview cell={cell} attributeTitle="Company Name" sourceOrder={["forbes"]} threshold={threshold} saving={false} onDecide={() => {}} />,
  );
}

describe("CellReview reason", () => {
  it("compares the confidence with the threshold", () => {
    expect(render(0.75)).toContain("Confidence 0.33 is below the auto-accept threshold 0.75.");
  });

  it("explains a run whose engine found no threshold", () => {
    expect(render(null)).toContain("No threshold meets the error tolerance");
  });

  it("says nothing about the threshold before the run summary has loaded", () => {
    const html = render(undefined);
    expect(html).not.toContain("No threshold meets");
    expect(html).not.toContain("below the auto-accept threshold");
  });
});
