import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Job, JobErrorCode } from "../api/jobs";
import { useJob, type JobLoad } from "../utils/jobs";
import { JobPage } from "./JobPage";

const NOW = Date.parse("2026-11-30T14:07:23Z");
vi.mock("../utils/jobs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../utils/jobs")>()),
  useJob: vi.fn(),
  useNow: () => NOW,
}));

const ID = "3f9a1c7e5b2d4a60";
const chunks = { total: 0, queued: 0, running: 0, succeeded: 0, failed: 0, skipped: 0 };
function job(override: Partial<Job> = {}): Job {
  return {
    job_id: ID,
    input_kind: "batch",
    source_name: "acme_list",
    filename: "acme_list.csv",
    n_rows: 3000,
    matching_method: "splink",
    fusion_method: "tuned",
    state: "running",
    stage: "matching",
    chunks: { ...chunks, total: 5, succeeded: 2, running: 1, queued: 2 },
    created_at: "2026-11-30T14:05:09Z",
    started_at: "2026-11-30T14:05:11Z",
    finished_at: null,
    run_id: null,
    retry_of: null,
    retry_available: true,
    error: null,
    ...override,
  };
}

/** The page at a URL, with `useJob` answering `loaded`. */
function render(loaded: JobLoad, url = `/jobs/${ID}`): string {
  vi.mocked(useJob).mockReturnValue(loaded);
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/jobs/:jobId" element={<JobPage />} />
      </Routes>
    </MemoryRouter>,
  ).replaceAll("&#x27;", "'");
}

beforeEach(() => vi.mocked(useJob).mockReset());

describe("JobPage loads from the URL", () => {
  it("asks for the job whose id is in the address, as after a refresh", () => {
    const html = render({ job: job(), loading: false });
    expect(useJob).toHaveBeenCalledWith(ID);
    expect(html).toContain("Job 3f9a1c7e");
    expect(html).toContain("acme_list");
    expect(html).toContain(ID);
  });

  it("follows another id in another address", () => {
    render({ job: job({ job_id: "aaaaaaaaaaaaaaaa" }), loading: false }, "/jobs/aaaaaaaaaaaaaaaa");
    expect(useJob).toHaveBeenCalledWith("aaaaaaaaaaaaaaaa");
  });

  it("says it is loading before the first answer", () => {
    const html = render({ loading: true });
    expect(html).toContain("Loading the job…");
    expect(html).not.toContain("Retry");
  });

  it("says a job does not exist when the API answers 404", () => {
    const html = render({ loading: false, error: { message: "No job has this id.", status: 404, code: "job_not_found" } });
    expect(html).toContain("This job does not exist");
    expect(html).toContain("Back to Sources");
  });

  it("says jobs are off, or shows the load error, for the other failures", () => {
    expect(render({ loading: false, error: { message: "off", status: 503, code: "jobs_disabled" } })).toContain("Background jobs are turned off on this server.");
    const html = render({ loading: false, error: { message: "Failed to fetch" } });
    expect(html).toContain("Could not load the job: Failed to fetch");
  });

  it("keeps showing the job when a refresh fails, and says it is trying again", () => {
    const html = render({ job: job(), loading: false, error: { message: "Failed to fetch" } });
    expect(html).toContain("Could not refresh the job: Failed to fetch. Trying again.");
    expect(html).toContain("acme_list");
  });
});

describe("JobPage while the job is going", () => {
  it("shows the stage stepper with one current step and the chunk progress", () => {
    const html = render({ job: job(), loading: false });
    expect(html.match(/aria-current="step"/g)).toHaveLength(1);
    expect(html).toContain("2 of 5 chunks matched, 1 running");
    for (const label of ["Queued", "Preparing the data", "Matching", "Merging the matches", "Fusing the records", "Publishing the run", "Done"]) {
      expect(html).toContain(label);
    }
  });

  it("shows the elapsed time and says the page updates by itself", () => {
    const html = render({ job: job(), loading: false });
    expect(html).toContain("Elapsed 2 min 14 s. This page updates by itself.");
  });

  it("explains a queued job", () => {
    const html = render({ job: job({ state: "queued", stage: "queued", chunks }), loading: false });
    expect(html).toContain("Waiting for a worker to pick it up.");
  });

  it("offers no Retry and no way to open a run", () => {
    for (const state of ["queued", "running"] as const) {
      const html = render({ job: job({ state }), loading: false });
      expect(html).not.toContain("Retry");
      expect(html).not.toContain("Open the run");
    }
  });
});

describe("JobPage after the job failed", () => {
  const failed = (code: JobErrorCode, stage: Job["stage"] = "fusing") =>
    job({ state: "failed", stage, finished_at: "2026-11-30T14:06:09Z", error: { code, message: "from the worker" } });

  it("shows Retry, the stage that failed and a plain message", () => {
    const html = render({ job: failed("fusion_failed"), loading: false });
    expect(html).toContain(">Retry</button>");
    expect(html).toContain("The job failed while it was fusing the records.");
    expect(html).toContain("Fusing the matched records into one record per company failed.");
    expect(html).not.toContain("Open the run");
    expect(html).not.toContain("This page updates by itself");
    expect(html).toContain("Took 1 min");
  });

  it("gives each error code its own message", () => {
    const worker = render({ job: failed("worker_lost", "matching"), loading: false });
    expect(worker).toContain("The worker stopped while it ran this job");
    const memory = render({ job: failed("matching_failed", "matching"), loading: false });
    expect(memory).toContain("12 GB");
    const budget = render({ job: failed("jev_budget_exceeded"), loading: false });
    expect(budget).toContain("This job exceeded its Jev budget.");
    expect(budget).toContain("choose Splink matching and tuned rules");
  });

  it("marks the failed step in the stepper", () => {
    const html = render({ job: failed("fusion_failed"), loading: false });
    expect(html).toContain("stage is-failed");
    expect(html).not.toContain('aria-current="step"');
  });

  it("shows Retry only on a failed job", () => {
    const states: Job["state"][] = ["queued", "running", "succeeded", "failed"];
    const withRetry = states.filter((state) => render({ job: job({ state, run_id: state === "succeeded" ? "upload-1" : null }), loading: false }).includes(">Retry</button>"));
    expect(withRetry).toEqual(["failed"]);
  });

  it("hides Retry when the backend offers no retry", () => {
    const html = render({ job: failed("fusion_failed"), loading: false });
    expect(html).toContain(">Retry</button>");
    const noRetry = render({ job: { ...failed("fusion_failed"), retry_available: false }, loading: false });
    expect(noRetry).not.toContain("Retry");
  });

  it("links to the job that was retried", () => {
    const html = render({ job: job({ retry_of: "aaaaaaaaaaaaaaaa" }), loading: false });
    expect(html).toContain('href="/jobs/aaaaaaaaaaaaaaaa"');
  });
});

describe("JobPage after the job succeeded", () => {
  it("opens the new run in review and export", () => {
    const html = render({
      job: job({ state: "succeeded", stage: "done", run_id: "upload-20261130-140509-3f9a1c7e", finished_at: "2026-11-30T14:06:09Z" }),
      loading: false,
    });
    expect(html).toContain("The run is ready.");
    expect(html).toContain('href="/runs/upload-20261130-140509-3f9a1c7e/review"');
    expect(html).toContain(">Open the run</a>");
    expect(html).toContain('href="/runs/upload-20261130-140509-3f9a1c7e/export"');
    expect(html).not.toContain("Retry");
    expect(html).not.toContain('aria-current="step"');
  });

  it("describes a single-company job by its input", () => {
    const html = render({ job: job({ input_kind: "single", filename: null, n_rows: 1 }), loading: false });
    expect(html).toContain("One company");
  });
});
