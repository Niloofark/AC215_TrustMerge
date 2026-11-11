import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Cell, type CellPage, type RunSummary } from "../api/client";
import { useApi, useDebouncedValue } from "../utils/hooks";
import { THRESHOLD_DEBOUNCE_MS } from "../utils/routes";
import { ReviewPage } from "./ReviewPage";

// By default the debounce passes values straight through; a test that needs a value that has not settled yet replaces it.
vi.mock("../utils/hooks", () => ({
  useApi: vi.fn(),
  useAttributeTitles: () => (name: string) => name,
  useDebouncedValue: vi.fn((value: unknown) => value),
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
  vi.mocked(useApi).mockReturnValueOnce(summaryState).mockReturnValue(queueState);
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

/** One value waiting for review, so the page shows a card for it. */
const waiting: Cell = {
  cell_id: "acme.name",
  entity_key: "acme",
  cluster_id: "c1",
  entity_name: "Acme",
  attribute: "name",
  fused_value: "Acme Corp",
  confidence: 0.82,
  confidence_source: "model",
  support: 1,
  n_sources: 1,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: "Acme Corp",
  evidence: "One source gives this value.",
  options: [
    { value: "Acme Corp", sources: ["forbes"], record_ids: ["f1"], support: 1, share: 1, score: 0.82, is_selected: true },
  ],
  candidates: [],
  decision: null,
};

describe("ReviewPage while the slider moves", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(useDebouncedValue).mockImplementation((value: unknown) => value);
  });

  /**
   * Renders the page for a reviewer who has dragged the slider to 0.80, which the URL holds, while the debounce has not
   * settled on it yet: the value it last settled on is 0.70, and the summary and `queue` were fetched for that.
   */
  function renderBeforeSettling(queue: CellPage) {
    vi.mocked(useDebouncedValue).mockImplementation(((value: unknown, delay?: number) =>
      delay === THRESHOLD_DEBOUNCE_MS ? 0.7 : value) as typeof useDebouncedValue);
    const summaryRequest = vi.spyOn(api, "summary").mockResolvedValue(summary(0.7));
    const cellsRequest = vi.spyOn(api, "cells").mockResolvedValue(queue);
    // The page's first useApi call is the summary and the second is the queue; each runs its request as the real hook would.
    vi.mocked(useApi).mockReset();
    let calls = 0;
    vi.mocked(useApi).mockImplementation(((load: () => Promise<unknown>) => {
      void load();
      const data = calls++ % 2 === 0 ? summary(0.7) : queue;
      return { data, loading: false, reload: () => {} };
    }) as typeof useApi);

    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={["/runs/calibrated/review?threshold=0.80"]}>
        <Routes>
          <Route path="/runs/:runId/review" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>,
    );
    return { html, summaryRequest, cellsRequest };
  }

  it("asks the API for the settled threshold, while the slider and its output follow the reviewer at once", () => {
    // Every step used to send its own requests, and the app's rate limit refused some.
    const { html, summaryRequest, cellsRequest } = renderBeforeSettling(emptyQueue);

    expect(summaryRequest).toHaveBeenCalledTimes(1);
    expect(summaryRequest).toHaveBeenCalledWith("calibrated", 0.7);
    expect(cellsRequest).toHaveBeenCalledTimes(1);
    expect(cellsRequest).toHaveBeenCalledWith("calibrated", expect.objectContaining({ threshold: 0.7 }));
    expect(html).toContain("0.80</output>");
    expect(html).toMatch(/<input[^>]*type="range"[^>]*value="0\.8"/);
  });

  it("states the threshold the queue on screen was fetched for, not the one the slider shows", () => {
    // The card must not read "below the threshold 0.80" for a queue that was fetched at 0.70.
    const { html } = renderBeforeSettling({ total: 1, offset: 0, limit: 50, items: [waiting] });

    expect(html).toMatch(/is below the auto-accept threshold (<!-- -->)?0\.70\./);
    expect(html).not.toMatch(/auto-accept threshold (<!-- -->)?0\.80/);
    expect(html).toContain("0.80</output>");
  });

  it("says nothing is waiting at the threshold the empty queue was fetched for", () => {
    const { html } = renderBeforeSettling(emptyQueue);

    expect(html).toMatch(/Nothing is waiting for review at threshold (<!-- -->)?0\.70\./);
    expect(html).not.toMatch(/at threshold (<!-- -->)?0\.80/);
    expect(html).toContain("0.80</output>");
  });
});
