import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { CellPage, RunSummary } from "../api/client";
import { useApi } from "../utils/hooks";
import { ReviewPage } from "./ReviewPage";

vi.mock("../utils/hooks", () => ({
  useApi: vi.fn(),
  useAttributeTitles: () => (name: string) => name,
  useDebouncedValue: (value: string) => value,
  useShortcuts: () => {},
}));

/** The summary as the API returns it for a request at `applied`: `threshold` is the applied one. */
function summary(applied: number): RunSummary {
  // Typed, not cast, so a change to the API schema shows up here as a type error.
  const value: RunSummary = {
    run_id: "calibrated",
    method: "Fusion calibrated",
    description: "",
    created_at: null,
    is_sample: false,
    n_entities: 1,
    n_cells: 8,
    confidence_source: "model",
    threshold: applied,
    default_threshold: 0.9571906453635743,
    attributes: ["name"],
    sources: [{ name: "forbes", n_records: 1 }],
    counts: { total: 8, auto_accepted: 1, needs_review: 2, unresolved: 5, reviewed: 0, pending_review: 2 },
    per_attribute: [],
    scores: null,
  };
  return value;
}

const emptyQueue: CellPage = { total: 0, offset: 0, limit: 50, items: [] };

function render(url: string, applied: number): string {
  // The page's first useApi call is the summary; the rest (the queue) get an empty page.
  vi.mocked(useApi).mockReset();
  const summaryState: ReturnType<typeof useApi<RunSummary>> = { data: summary(applied), loading: false, reload: () => {} };
  const queueState: ReturnType<typeof useApi<CellPage>> = { data: emptyQueue, loading: false, reload: () => {} };
  // useApi is generic, so the mock's return type is unknown-typed; the states above are checked against the hook.
  vi.mocked(useApi).mockReturnValueOnce(summaryState as never).mockReturnValue(queueState as never);
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/runs/:runId/review" element={<ReviewPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("ReviewPage threshold", () => {
  it("starts at the run's own default, with three decimals and no reset", () => {
    const html = render("/runs/calibrated/review", 0.9571906453635743);
    expect(html).toContain("0.957</output>");
    expect(html).not.toMatch(/Use the run.{1,6}s default/);
  });

  it("offers the run's default, not the applied threshold, after the reviewer moves the slider", () => {
    // The summary was fetched at 0.80, so its `threshold` is 0.80; the reset must name the run's own 0.957.
    const html = render("/runs/calibrated/review?threshold=0.80", 0.8);
    expect(html).toContain("0.80</output>");
    expect(html).toMatch(/Use the run.{1,6}s default \(<!-- -->0\.957<!-- -->\)|Use the run.{1,6}s default \(0\.957\)/);
  });
});
