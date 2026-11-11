import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type CellPage, type RunSummary } from "../api/client";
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

describe("ReviewPage while the slider moves", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.mocked(useDebouncedValue).mockImplementation((value: unknown) => value);
  });

  it("asks the API for the settled threshold, while the slider and its output follow the reviewer at once", () => {
    // The reviewer has dragged the slider to 0.80, which the URL holds, but the debounce has not settled on it yet:
    // the value it last settled on is 0.70. Every step used to send its own requests, and the app's rate limit refused some.
    vi.mocked(useDebouncedValue).mockImplementation(((value: unknown, delay?: number) =>
      delay === THRESHOLD_DEBOUNCE_MS ? 0.7 : value) as typeof useDebouncedValue);
    const summaryRequest = vi.spyOn(api, "summary").mockResolvedValue(summary(0.7));
    const cellsRequest = vi.spyOn(api, "cells").mockResolvedValue(emptyQueue);
    // The page's first useApi call is the summary and the second is the queue; each runs its request as the real hook would.
    vi.mocked(useApi).mockReset();
    let calls = 0;
    vi.mocked(useApi).mockImplementation(((load: () => Promise<unknown>) => {
      void load();
      const data = calls++ % 2 === 0 ? summary(0.7) : emptyQueue;
      return { data, loading: false, reload: () => {} };
    }) as typeof useApi);

    const html = renderToStaticMarkup(
      <MemoryRouter initialEntries={["/runs/calibrated/review?threshold=0.80"]}>
        <Routes>
          <Route path="/runs/:runId/review" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(summaryRequest).toHaveBeenCalledTimes(1);
    expect(summaryRequest).toHaveBeenCalledWith("calibrated", 0.7);
    expect(cellsRequest).toHaveBeenCalledTimes(1);
    expect(cellsRequest).toHaveBeenCalledWith("calibrated", expect.objectContaining({ threshold: 0.7 }));
    expect(html).toContain("0.80</output>");
    expect(html).toMatch(/<input[^>]*type="range"[^>]*value="0\.8"/);
  });
});
