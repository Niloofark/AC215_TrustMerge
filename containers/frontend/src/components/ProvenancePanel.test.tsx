import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CellDetail } from "../api/client";
import { useApi } from "../utils/hooks";
import { ProvenancePanel } from "./ProvenancePanel";

vi.mock("../utils/hooks", () => ({ useApi: vi.fn() }));

const normalizedEdit: CellDetail = {
  cell_id: "acme.founded",
  entity_key: "acme",
  cluster_id: "acme",
  entity_name: "Acme",
  attribute: "founded",
  fused_value: "1921-01-01",
  confidence: 0.5,
  confidence_source: "agreement",
  support: 1,
  n_sources: 2,
  auto_status: "needs_review",
  final_status: "reviewer_edited",
  final_value: "1925-12-31",
  final_sources: ["fullcontact"],
  evidence: "Sources give different years.",
  options: [{
    value: "1925-01-01", sources: ["fullcontact"], record_ids: ["r1"],
    support: 1, share: 0.5, score: null, is_selected: false,
  }],
  candidates: [{ record_id: "r1", source: "fullcontact", value: "1925-01-01", score: null }],
  decision: {
    decision_id: "d1", run_id: "tiny", cell_id: "acme.founded", cluster_id: "acme",
    attribute: "founded", action: "edit", value: "1925-12-31", previous_value: "1921-01-01",
    fusion_decision: "review", reviewer: "Andrew", note: null, created_at: "2026-10-18T12:00:00Z",
  },
  history: [],
};

function renderDetail(data: CellDetail) {
  vi.mocked(useApi).mockReturnValue({ data, loading: false, reload: vi.fn() });
  return renderToStaticMarkup(
    <ProvenancePanel runId="tiny" cellId={data.cell_id} confidence={null} titleOf={() => "Founding date"} />,
  );
}

afterEach(() => vi.clearAllMocks());

describe("ProvenancePanel sources", () => {
  it("shows API source support for an edit that differs from the grouped option text", () => {
    expect(renderDetail(normalizedEdit)).toContain("Sources: fullcontact");
  });

  it("distinguishes an unsupported reviewer value from normalized source support", () => {
    expect(renderDetail({ ...normalizedEdit, final_value: "2000-01-01", final_sources: [] }))
      .toContain("Sources: none (reviewer-provided value)");
  });

  it("does not infer support from the original options for an unresolved decision", () => {
    const html = renderDetail({ ...normalizedEdit, final_status: "reviewer_unresolved", final_value: "", final_sources: [] });
    expect(html).toContain("Sources: none");
    expect(html).not.toContain("Sources: fullcontact");
  });
});

describe("ProvenancePanel history", () => {
  it("shows the run's label when the reviewer acted", () => {
    const html = renderDetail({ ...normalizedEdit, history: [normalizedEdit.decision!] });
    expect(html).toContain("needed review, was “1921-01-01”");
  });
});
