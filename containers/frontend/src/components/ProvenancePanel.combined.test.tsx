import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { CellDetail } from "../api/client";
import { useApi } from "../utils/hooks";
import { ProvenancePanel } from "./ProvenancePanel";

vi.mock("../utils/hooks", () => ({ useApi: vi.fn() }));

const COMBINED = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]';

// Smiths Group: fusion combines DBpedia's and FullContact's founders, as in the validation gold.
const smiths: CellDetail = {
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
  final_sources: ["dbpedia", "fullcontact"],
  evidence: "0 of 2 sources agree with the selected value.",
  options: [
    {
      value: COMBINED, sources: ["dbpedia", "fullcontact"], record_ids: ["d9", "f9"],
      support: 0, share: 0, score: null, is_selected: true,
    },
    {
      value: '["Samuel Smith (watchmaker)"]', sources: ["dbpedia"], record_ids: ["d9"],
      support: 1, share: 0.5, score: null, is_selected: false,
    },
  ],
  candidates: [],
  decision: null,
  history: [],
};

describe("ProvenancePanel combined key people", () => {
  it("names the combined sources instead of a full source share", () => {
    vi.mocked(useApi).mockReturnValue({ data: smiths, loading: false, reload: vi.fn() });
    const html = renderToStaticMarkup(
      <ProvenancePanel runId="people" cellId={smiths.cell_id} confidence={0.25} titleOf={() => "Key People"} />,
    );
    expect(html).toContain("Combines dbpedia, fullcontact; no source gives this list whole.");
    expect(html).not.toContain("100% source share");
    expect(html).toContain("50% source share"); // the single-source option keeps its share
  });
});
