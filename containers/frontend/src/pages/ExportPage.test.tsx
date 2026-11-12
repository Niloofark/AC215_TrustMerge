import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { RecordPage, RunSummary } from "../api/client";
import { useApi } from "../utils/hooks";
import { ExportPage } from "./ExportPage";

vi.mock("../utils/hooks", () => ({
  useApi: vi.fn(),
  useAttributeTitles: () => (name: string) => name,
  useDebouncedValue: (value: unknown) => value,
}));

// The provenance panel fetches its own cell; this page's markup is what is under test.
vi.mock("../components/ProvenancePanel", () => ({ ProvenancePanel: () => null }));

const run: RunSummary = {
  run_id: "calibrated",
  method: "Fusion calibrated",
  description: "",
  created_at: null,
  is_sample: false,
  n_entities: 1,
  n_cells: 3,
  confidence_source: "model",
  threshold: 0.9571906453635743,
  default_threshold: 0.9571906453635743,
  attributes: ["name", "keypeople", "city"],
  sources: [{ name: "forbes", n_records: 1 }],
  counts: { total: 3, auto_accepted: 1, needs_review: 1, unresolved: 1, reviewed: 0, pending_review: 1 },
  per_attribute: [],
  scores: null,
};

const records: RecordPage = {
  total: 1,
  offset: 0,
  limit: 50,
  items: [
    {
      entity_key: "acme",
      cluster_id: "c1",
      name: "Acme",
      sources: ["forbes"],
      cells: {
        name: { cell_id: "acme.name", value: "Acme", status: "auto_accepted", confidence: 0.99 },
        keypeople: { cell_id: "acme.keypeople", value: '["Raphael Bemporad", "Ann Lee"]', status: "needs_review", confidence: 0.4 },
        city: { cell_id: "acme.city", value: "", status: "unresolved", confidence: null },
      },
    },
  ],
};

function render(): string {
  vi.mocked(useApi).mockReset();
  // The page's first useApi call is the summary, then the records.
  vi.mocked(useApi)
    .mockReturnValueOnce({ data: run, loading: false, reload: () => {} })
    .mockReturnValue({ data: records, loading: false, reload: () => {} });
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={["/runs/calibrated/export"]}>
      <Routes>
        <Route path="/runs/:runId/export" element={<ExportPage />} />
      </Routes>
    </MemoryRouter>,
  ).replaceAll("&#x27;", "'").replaceAll("&quot;", '"');
}

describe("ExportPage", () => {
  const html = render();

  it("explains the colours above the table, in the words of the cells' real styles", () => {
    const legend =
      'Plain: auto-accepted · amber, dashed: needs review · indigo ✓ ✎ ✕: reviewer decision · italic "no value": no source gives one, or a reviewer marked it unresolved (✕). Click a value to see its sources.';
    expect(html).toContain(legend);
    expect(html.indexOf(legend)).toBeLessThan(html.indexOf("<table"));
  });

  it("shows a cell with no source value as no value, and says why in its tooltip and label", () => {
    expect(html).toContain('<span class="value-empty">no value</span>');
    expect(html).not.toContain(">unresolved<");
    expect(html).toContain(", No source value</span>");
    expect(html).toContain('title="No value\nNo source value, confidence none"');
  });

  it("offers the highlight by the new name", () => {
    expect(html).toContain('<option value="unresolved">No source value</option>');
  });

  it("shows key people as names", () => {
    expect(html).toContain("Raphael Bemporad, Ann Lee");
    expect(html).not.toContain('["Raphael');
  });

  it("describes the CSV under the download buttons, with the threshold in use and what its unresolved means", () => {
    const after = html.slice(html.indexOf("Download decision log"));
    expect(after).toContain(
      "One row per company: each attribute's value, status, confidence and source records, at threshold 0.957.",
    );
    expect(after).toContain("(In the CSV, status unresolved means no source gives a value.)");
  });

  it("says what a reviewer's Mark unresolved exports as", () => {
    const after = html.slice(html.indexOf("Download decision log"));
    expect(after).toContain("A reviewer’s Mark unresolved exports as reviewer_unresolved.");
  });

  it("shows the run's method as a second header line", () => {
    expect(html).toMatch(/<p class="head-method[^"]*">Fusion calibrated<\/p>/);
  });
});
