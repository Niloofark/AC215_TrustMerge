import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type Cell, type CellPage, type RunSummary } from "../api/client";
import { useApi, useDebouncedValue, useShortcuts } from "../utils/hooks";
import { THRESHOLD_DEBOUNCE_MS } from "../utils/routes";
import { ReviewPage } from "./ReviewPage";

// By default the debounce passes values straight through; a test that needs a value that has not settled yet replaces it.
vi.mock("../utils/hooks", () => ({
  useApi: vi.fn(),
  useAttributeTitles: () => (name: string) => name,
  useDebouncedValue: vi.fn((value: unknown) => value),
  useShortcuts: vi.fn(),
}));

/** The summary as the API returns it for a request at `applied`: `threshold` is the applied one. */
function summary(applied: number, override: Partial<RunSummary> = {}): RunSummary {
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
    ...override,
  };
  return value;
}

/** The markup with its escaped apostrophes restored, so a test can read the sentence the page shows. */
const readable = (html: string) => html.replaceAll("&#x27;", "'");

const emptyQueue: CellPage = { total: 0, offset: 0, limit: 50, items: [] };

function render(url: string, applied: number, override: Partial<RunSummary> = {}): string {
  // The page's first useApi call is the summary; the rest (the queue) get an empty page.
  vi.mocked(useApi).mockReset();
  const summaryState: ReturnType<typeof useApi<RunSummary>> = { data: summary(applied, override), loading: false, reload: () => {} };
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
    expect(html).not.toContain("Reset to");
  });

  it("offers the run's default, not the applied threshold, after the reviewer moves the slider", () => {
    // The summary was fetched at 0.80, so its `threshold` is 0.80; the reset must name the run's own 0.957.
    const html = render("/runs/calibrated/review?threshold=0.80", 0.8);
    expect(html).toContain("0.80</output>");
    expect(html).toContain(">Reset to 0.957</button>");
    expect(html).not.toContain("Use the run");
  });

  const GENERIC =
    "fusion picks a run's threshold on its validation companies, for the run's error tolerance; a run saved without one uses the API's default. A validation result, not a guarantee.";

  it("explains a calibrated run's default under the slider, and that moving it is a what-if", () => {
    const html = readable(render("/runs/calibrated/review", 0.9571906453635743));
    expect(html).toContain(`Default 0.957: ${GENERIC}`);
    expect(html).not.toMatch(/95% sure|at most 5%/);
    expect(html).toContain("Moving the slider is a what-if: the counts, queue and export use it; the saved run does not change.");
    expect(html.indexOf('type="range"')).toBeLessThan(html.indexOf("Default 0.957"));
  });

  it("gives a run without a calibrated model the same text, with its own value", () => {
    const html = readable(render("/runs/p1_sample/review", 0.75, { confidence_source: "agreement", default_threshold: 0.75 }));
    expect(html).toContain(`Default 0.75: ${GENERIC}`);
    expect(html).not.toContain("without a calibrated model");
    expect(html).toContain("Moving the slider is a what-if");
  });
});

describe("ReviewPage wording", () => {
  const html = () => readable(render("/runs/calibrated/review", 0.9571906453635743));

  it("says how many values are left, not 'of' the same number", () => {
    expect(html()).toContain("2 values left to review · 0 reviewed so far");
    expect(readable(render("/runs/calibrated/review", 0.9571906453635743, { counts: { ...summary(0.95).counts, pending_review: 1, reviewed: 1 } }))).toContain(
      "1 value left to review · 1 reviewed so far",
    );
    expect(html()).not.toContain("values waiting");
  });

  it("shows the run's method as a second header line", () => {
    expect(html()).toMatch(/<p class="head-method[^"]*">Fusion calibrated<\/p>/);
  });

  it("names the no-source-value count by what it is", () => {
    expect(html()).toContain("No source value");
    expect(html()).not.toContain("Unresolved");
  });

  it("explains the queue order and what is in it", () => {
    expect(html()).toContain(
      "Lowest confidence first. Many of these are wrong matches or source errors: check the record names under each value.",
    );
  });

  it("tells the reviewer where decisions go and that they cannot be undone", () => {
    expect(html()).toContain(
      "Each decision is saved immediately to the shared decision log with your name, the value it replaces and what the pipeline had decided. It can't be undone here.",
    );
  });

  it("has keyboard shortcuts off, with a checkbox that turns them on", () => {
    const markup = html();
    expect(markup).toMatch(/<input[^>]*type="checkbox"[^>]*\/><span>Use keyboard shortcuts<\/span>/);
    expect(markup).not.toMatch(/<input[^>]*type="checkbox"[^>]*checked/);
    expect(markup.indexOf("Use keyboard shortcuts")).toBeGreaterThan(markup.indexOf("<summary>Keyboard shortcuts</summary>"));
    expect(vi.mocked(useShortcuts).mock.calls.at(-1)?.[1]).toBe(false);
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

  it("labels the confidence in the queue list", () => {
    const { html } = renderBeforeSettling({ total: 1, offset: 0, limit: 50, items: [waiting] });
    expect(html).toMatch(/<span class="qi-confidence"[^>]*>conf\. 0\.82<\/span>/);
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
