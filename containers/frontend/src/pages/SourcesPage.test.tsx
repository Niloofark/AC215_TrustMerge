import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, type SourcePreview } from "../api/client";
import { jobsApi, type Capabilities, type Job, type JobPage } from "../api/jobs";
import { JobEntryPoints, JobsTable } from "../components/JobsList";
import { useApi } from "../utils/hooks";
import { SourcesPage } from "./SourcesPage";

vi.mock("../utils/hooks", () => ({ useApi: vi.fn() }));
// The recent-jobs list has its own state tests below; here it only has to be there or not.
vi.mock("../components/JobsList", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../components/JobsList")>()),
  JobsList: () => "RECENT JOBS LIST",
}));

const ok = { available: true, reason: null };
function caps(override: Partial<Capabilities> = {}): Capabilities {
  return {
    jobs_enabled: true,
    queue_reachable: true,
    workers: 1,
    jobs_available: true,
    max_upload_bytes: 26_214_400,
    max_rows: 20_000,
    max_columns: 50,
    chunk_rows: 2000,
    jev_max_rows: 2000,
    matching: { splink: ok, jev: ok },
    fusion: { tuned: ok, calibrated: ok, jev: ok },
    extract: { available: false, reason: "Reading pasted text is turned off on this server.", model: null, max_chars: 20_000 },
    ...override,
  };
}
const off = (reason: string, override: Partial<Capabilities> = {}) => {
  const method = { available: false, reason };
  return caps({ jobs_available: false, matching: { splink: method, jev: method }, fusion: { tuned: method, calibrated: method, jev: method }, ...override });
};

type State = { data?: unknown; loading?: boolean; error?: string };
/** The page with each of its requests answered from `answers`; the run summary (an inline loader) gets nothing. */
function render(capabilities: State): string {
  vi.mocked(useApi).mockReset();
  const answer = (state: State) => ({ data: state.data, loading: state.loading ?? false, error: state.error, reload: () => {} });
  vi.mocked(useApi).mockImplementation(((load: unknown) => {
    if (load === jobsApi.capabilities) return answer(capabilities);
    if (load === api.runs) return answer({ data: [] });
    if (load === api.schema) return answer({ data: [] });
    return answer({});
  }) as never);
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={["/"]}>
      <SourcesPage />
    </MemoryRouter>,
  ).replaceAll("&#x27;", "'");
}

const JOB_ENTRY = ["Run the pipeline", "One company", "RECENT JOBS LIST"];
const REASON = "Running the pipeline from the app is off.";

beforeEach(() => vi.mocked(useApi).mockReset());

describe("SourcesPage with jobs available", () => {
  it("shows the way into the job flow and the recent jobs", () => {
    const html = render({ data: caps() });
    for (const text of JOB_ENTRY) expect(html).toContain(text);
    expect(html).toContain('href="/jobs/new?kind=company"');
    expect(html).not.toContain(REASON);
  });
});

describe("SourcesPage with jobs not available", () => {
  it.each([
    ["jobs are turned off", off("Background jobs are turned off on this server.", { jobs_enabled: false }), "Background jobs are turned off on this server."],
    ["the queue is down", off("The job queue is not reachable.", { queue_reachable: false }), "The job queue is not reachable."],
  ])("shows no job entry point or history, only the reason, when %s", (_name, capabilities, reason) => {
    const html = render({ data: capabilities });
    expect(html).toContain(`${REASON} ${reason}`);
    for (const text of [...JOB_ENTRY, "Run the pipeline with this file", "A CSV file", "Recent jobs"]) expect(html).not.toContain(text);
    expect(html).not.toContain('href="/jobs/new');
  });

  it("links from public review to the configured job form", () => {
    const url = "https://jobs.example.org/jobs/new";
    const html = render({ data: off("Jobs are off here.", { jobs_enabled: false, job_form_url: url }) });
    expect(html).toContain(`href="${url}">Submit a job`);
    expect(html).not.toContain(REASON);
    expect(html).not.toContain("RECENT JOBS LIST");
  });

  it("keeps Recent jobs visible but hides start buttons when no worker runs", () => {
    const html = render({ data: off("No worker is running.", { workers: 0 }) });
    expect(html).toContain("RECENT JOBS LIST");
    expect(html).toContain(`${REASON} No worker is running.`);
    expect(html).not.toContain('href="/jobs/new');
  });

  it("looks finished, not broken: the rest of the page is there", () => {
    const html = render({ data: off("No worker is running.") });
    expect(html).toContain("Preview another source (CSV)");
    expect(html).toContain("Reference columns mapped to target schema:");
  });

  it("shows nothing about jobs until the capabilities have loaded", () => {
    const html = render({ loading: true });
    for (const text of [...JOB_ENTRY, REASON]) expect(html).not.toContain(text);
  });

  it("shows one line, and no entry point, when the capabilities can't be read", () => {
    const html = render({ error: "Request failed with status 404" });
    expect(html).toContain(`${REASON} The job queue could not be checked.`);
    for (const text of JOB_ENTRY) expect(html).not.toContain(text);
  });
});

describe("JobEntryPoints", () => {
  const PREVIEW: SourcePreview = { filename: "acme.csv", n_rows: 3, n_columns: 2, columns: [], unmapped_required: [] };
  const FILE = new File(["a,b\n"], "acme.csv");
  const render = (props: Parameters<typeof JobEntryPoints>[0]) =>
    renderToStaticMarkup(
      <MemoryRouter>
        <JobEntryPoints {...props} />
      </MemoryRouter>,
    );

  it("offers to run the pipeline with the previewed file, and with one company", () => {
    const html = render({ capabilities: caps(), file: FILE, preview: PREVIEW });
    expect(html).toContain(">Run the pipeline with this file</a>");
    expect(html).toContain('href="/jobs/new"');
    expect(html).toContain(">One company</a>");
  });

  it("offers a plain link to a CSV file when nothing is previewed", () => {
    const html = render({ capabilities: caps() });
    expect(html).not.toContain("Run the pipeline with this file");
    expect(html).toContain(">A CSV file</a>");
  });

  it("offers Paste text only when text reading is available", () => {
    expect(render({ capabilities: caps({ extract: { available: true, reason: null, model: "test", max_chars: 20_000 } }) })).toContain('href="/jobs/new?kind=text"');
    expect(render({ capabilities: caps() })).not.toContain('href="/jobs/new?kind=text"');
  });

  it("offers no button, even with a previewed file, when jobs are not available", () => {
    const html = render({ capabilities: off("No worker is running."), file: FILE, preview: PREVIEW });
    expect(html).not.toContain("Run the pipeline with this file");
    expect(html).not.toContain("<a ");
    expect(html).toContain(`${REASON} No worker is running.`);
  });
});

describe("JobsTable", () => {
  const job = (id: string, override: Partial<Job> = {}): Job => ({
    job_id: id,
    input_kind: "batch",
    source_name: `source_${id.slice(0, 2)}`,
    filename: "acme.csv",
    n_rows: 12_345,
    matching_method: "splink",
    fusion_method: "tuned",
    state: "succeeded",
    stage: "done",
    chunks: { total: 0, queued: 0, running: 0, succeeded: 0, failed: 0, skipped: 0 },
    created_at: "2026-11-30T14:05:09Z",
    started_at: null,
    finished_at: null,
    run_id: null,
    retry_of: null,
    retry_available: true,
    error: null,
    ...override,
  });
  const table = (props: Partial<Parameters<typeof JobsTable>[0]> = {}) =>
    renderToStaticMarkup(
      <MemoryRouter>
        <JobsTable loading={false} offset={0} state="" onOffset={() => {}} onState={() => {}} {...props} />
      </MemoryRouter>,
    );

  it("says it is loading", () => {
    expect(table({ loading: true })).toContain("Loading jobs…");
  });

  it("says when there are no jobs yet, and when a filter matches none", () => {
    const empty: JobPage = { items: [], total: 0 };
    expect(table({ page: empty })).toContain("No jobs yet. Start one with a CSV file or one company.");
    expect(table({ page: empty, state: "failed" })).toContain("No failed jobs.");
  });

  it("shows the load error", () => {
    expect(table({ error: "Request failed with status 500" })).toContain("Could not load the jobs: Request failed with status 500");
  });

  it("lists each job with its state, its rows and a link to its page", () => {
    const running = job("aaaaaaaaaaaaaaaa", { state: "running", stage: "matching", chunks: { total: 4, queued: 1, running: 1, succeeded: 2, failed: 0, skipped: 0 } });
    const html = table({ page: { items: [job("3f9a1c7e5b2d4a60"), running, job("bbbbbbbbbbbbbbbb", { state: "failed", input_kind: "single", filename: null })], total: 3 } });
    expect(html).toContain('href="/jobs/3f9a1c7e5b2d4a60"');
    expect(html).toContain("pill pill-ok");
    expect(html).toContain("pill pill-run");
    expect(html).toContain("pill pill-fail");
    expect(html).toContain("2 of 4 chunks matched, 1 running");
    expect(html).toContain("12,345");
    expect(html).toContain("one company");
    expect(html).toContain("1–3 of 3");
  });

  it("pages and filters by state", () => {
    const items = Array.from({ length: 10 }, (_, i) => job(`${String(i).padStart(2, "0")}aaaaaaaaaaaaaa`));
    const html = table({ page: { items, total: 25 }, offset: 10, state: "failed" });
    expect(html).toContain("11–20 of 25");
    expect(html).toMatch(/<option value="failed" selected="">Failed<\/option>/);
    for (const label of ["All", "Queued", "Running", "Succeeded"]) expect(html).toContain(label);
  });
});
