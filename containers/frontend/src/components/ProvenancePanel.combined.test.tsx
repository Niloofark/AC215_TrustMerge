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

  it("shows the key people as names, not as the JSON list, and calls the fused option Fusion's pick", () => {
    vi.mocked(useApi).mockReturnValue({ data: smiths, loading: false, reload: vi.fn() });
    const html = renderToStaticMarkup(
      <ProvenancePanel runId="people" cellId={smiths.cell_id} confidence={0.25} titleOf={() => "Key People"} />,
    );
    expect(html).toContain("Selected: Samuel Smith (watchmaker), Candace Bradshaw");
    expect(html).toContain('<span class="fused-tag">Fusion&#x27;s pick</span>');
    expect(html).not.toContain("Fused value");
    expect(html).not.toContain("[&quot;");
  });
});

// A-Mobile: dbpedia's label "Telecommunication" is broad, so fusion maps it to a GICS industry.
const aMobile: CellDetail = {
  cell_id: "a-mobile.industry",
  entity_key: "a-mobile",
  cluster_id: "c3",
  entity_name: "A-Mobile",
  attribute: "industry",
  fused_value: "Diversified Telecommunication Services",
  confidence: 0.1132,
  confidence_source: "model",
  support: 0,
  n_sources: 1,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: "Diversified Telecommunication Services",
  final_sources: ["dbpedia"],
  evidence: "dbpedia's label 'Telecommunication' is broad; fusion maps it to this industry, so it doesn't count as agreement.",
  options: [
    {
      value: "Diversified Telecommunication Services", sources: ["dbpedia"], record_ids: ["d3"],
      support: 0, share: 0, score: 0.1132, is_selected: true,
    },
  ],
  candidates: [],
  decision: null,
  history: [],
};

const renderPanel = (cell: CellDetail) => {
  vi.mocked(useApi).mockReturnValue({ data: cell, loading: false, reload: vi.fn() });
  return renderToStaticMarkup(
    <ProvenancePanel runId="demo" cellId={cell.cell_id} confidence={cell.confidence} titleOf={() => "Industry"} />,
  );
};

describe("ProvenancePanel industry options", () => {
  it("says a mapped broad label does not count as agreement, instead of combining sources", () => {
    const html = renderPanel(aMobile);
    expect(html).toContain("dbpedia&#x27;s label is broad; fusion maps it to this value, so it doesn&#x27;t count as agreement.");
    expect(html).not.toContain("Combines");
    expect(html).not.toContain("no source gives this list whole");
  });

  it("leaves a normal option as it was", () => {
    const html = renderPanel({
      ...aMobile,
      n_sources: 2,
      options: [{ ...aMobile.options[0], sources: ["dbpedia", "forbes"], support: 2, share: 1, score: null }],
    });
    expect(html).toContain("dbpedia, forbes: 2 of 2 sources,");
    expect(html).toContain("100% source share");
    expect(html).not.toContain("gives a broad label");
  });

  it("leaves an option no source gives as it was", () => {
    const html = renderPanel({ ...aMobile, options: [{ ...aMobile.options[0], sources: [], record_ids: [], score: null }] });
    expect(html).toContain(": 0 of 1 source,");
    expect(html).toContain("0% source share");
    expect(html).not.toContain("gives a broad label");
  });

  it("says a mixed option has one of two sources in agreement, with the model's score and not a full source share", () => {
    // dbpedia's "Telecommunication" is mapped and forbes states the GICS name itself
    const html = renderPanel({
      ...aMobile,
      n_sources: 2,
      support: 1,
      confidence: 0.6,
      options: [{ ...aMobile.options[0], sources: ["dbpedia", "forbes"], record_ids: ["d3", "f3"], support: 1, share: 0.5, score: 0.6 }],
    });
    expect(html).toContain("dbpedia, forbes: 1 of 2 sources agree; 1 more gives a broad label that fusion maps to this value, score 0.60");
    expect(html).not.toContain("2 of 2 sources");
    expect(html).not.toContain("100% source share");
  });

  it("gives a mixed option without a score its share of agreeing sources", () => {
    const html = renderPanel({
      ...aMobile,
      n_sources: 2,
      support: 1,
      options: [{ ...aMobile.options[0], sources: ["dbpedia", "forbes"], record_ids: ["d3", "f3"], support: 1, share: 0.5, score: null }],
    });
    expect(html).toContain("1 of 2 sources agree; 1 more gives a broad label that fusion maps to this value, 50% source share");
    expect(html).not.toContain("100% source share");
  });
});
