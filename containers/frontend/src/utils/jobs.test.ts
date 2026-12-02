import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api/client";
import type { Capabilities, Job, JobErrorCode } from "../api/jobs";
import {
  CALIBRATED_AFTER_JEV,
  ENTRY_FIELDS,
  JOB_ERROR_TEXT,
  STAGE_ORDER,
  buildSingleRequest,
  buildSpec,
  chunkText,
  defaultSourceName,
  elapsedMs,
  emptyEntry,
  entryProblem,
  fileProblem,
  formatDuration,
  guessIdColumn,
  initialTargets,
  isFinal,
  isValidSourceName,
  jobErrorText,
  jobPath,
  methodsProblem,
  newIdempotencyKey,
  newJobPath,
  normalizeMethods,
  rememberPendingFile,
  stageSteps,
  startPolling,
  submitErrorText,
  submitProblem,
  takePendingFile,
  unavailableReason,
  type JobForm,
} from "./jobs";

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

const chunks = { total: 0, queued: 0, running: 0, succeeded: 0, failed: 0, skipped: 0 };
function job(override: Partial<Job> = {}): Job {
  return {
    job_id: "3f9a1c7e5b2d4a60",
    input_kind: "batch",
    source_name: "acme_list",
    filename: "acme_list.csv",
    n_rows: 30,
    matching_method: "splink",
    fusion_method: "tuned",
    state: "running",
    stage: "matching",
    chunks,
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

const form = (override: Partial<JobForm> = {}): JobForm => ({
  idColumn: "Company ID",
  targets: { "Company ID": "", "Company Name": "name", Country: "country" },
  sourceName: "acme_list",
  nRows: 30,
  methods: { matching: "splink", fusion: "tuned" },
  ...override,
});

describe("paths and states", () => {
  it("builds the job and new-job paths", () => {
    expect(jobPath("3f9a1c7e5b2d4a60")).toBe("/jobs/3f9a1c7e5b2d4a60");
    expect(newJobPath()).toBe("/jobs/new");
    expect(newJobPath("company")).toBe("/jobs/new?kind=company");
    expect(newJobPath("text")).toBe("/jobs/new?kind=text");
  });

  it("calls a job final only when it succeeded or failed", () => {
    expect(["queued", "running"].map((state) => isFinal({ state } as Job))).toEqual([false, false]);
    expect(["succeeded", "failed"].map((state) => isFinal({ state } as Job))).toEqual([true, true]);
  });
});

describe("pending file", () => {
  it("keeps a selected File in memory for one navigation only", () => {
    const file = new File(["id,name\n1,Acme\n"], "acme.csv");
    const preview = { filename: "acme.csv", n_rows: 1, n_columns: 2, columns: [], unmapped_required: [] };
    rememberPendingFile(file, preview);
    expect(takePendingFile()).toEqual({ file, preview });
    expect(takePendingFile()).toBeUndefined();
  });
});

describe("stageSteps", () => {
  const statuses = (override: Partial<Job>) => stageSteps(job(override)).map((step) => step.status);

  it("has one step per stage, in order", () => {
    expect(stageSteps(job()).map((step) => step.stage)).toEqual(STAGE_ORDER);
  });

  it("marks a queued job as waiting at the first step", () => {
    expect(statuses({ state: "queued", stage: "queued" })).toEqual(["current", "pending", "pending", "pending", "pending", "pending", "pending"]);
  });

  it("marks earlier stages done and the running one current", () => {
    expect(statuses({ stage: "matching" })).toEqual(["done", "done", "current", "pending", "pending", "pending", "pending"]);
  });

  it("marks the stage that failed, and leaves the later ones pending", () => {
    expect(statuses({ state: "failed", stage: "fusing" })).toEqual(["done", "done", "done", "done", "failed", "pending", "pending"]);
  });

  it("marks every step done when the job succeeded", () => {
    expect(new Set(statuses({ state: "succeeded", stage: "done" }))).toEqual(new Set(["done"]));
  });
});

describe("chunkText", () => {
  it("says how many chunks are matched once matching has started", () => {
    expect(chunkText(job({ chunks: { ...chunks, total: 5, succeeded: 2, running: 1, queued: 2 } }))).toBe("2 of 5 chunks matched, 1 running");
    expect(chunkText(job({ chunks: { ...chunks, total: 1, succeeded: 1 } }))).toBe("1 of 1 chunk matched");
  });

  it("mentions failed and skipped chunks", () => {
    expect(chunkText(job({ chunks: { ...chunks, total: 4, succeeded: 1, failed: 1, skipped: 2 } }))).toBe("1 of 4 chunks matched, 1 failed, 2 skipped");
  });

  it("says nothing before the file is split or before matching", () => {
    expect(chunkText(job({ stage: "preparing", chunks }))).toBeUndefined();
    expect(chunkText(job({ stage: "preparing", chunks: { ...chunks, total: 3 } }))).toBeUndefined();
  });
});

describe("time", () => {
  it("formats durations in plain units", () => {
    expect(formatDuration(0)).toBe("0 s");
    expect(formatDuration(45_900)).toBe("45 s");
    expect(formatDuration(134_000)).toBe("2 min 14 s");
    expect(formatDuration(120_000)).toBe("2 min");
    expect(formatDuration(3_900_000)).toBe("1 h 5 min");
    expect(formatDuration(-5)).toBe("0 s");
  });

  it("measures from creation to now while the job runs, and to its end when it is final", () => {
    const now = Date.parse("2026-11-30T14:07:23Z");
    expect(elapsedMs(job(), now)).toBe(134_000);
    expect(elapsedMs(job({ finished_at: "2026-11-30T14:06:09Z" }), now)).toBe(60_000);
  });
});

describe("error messages", () => {
  it("has a plain message for every worker error code", () => {
    const codes: JobErrorCode[] = [
      "not_implemented", "mapping_incomplete", "ingestion_failed", "matching_failed", "merge_failed", "fusion_failed",
      "publish_failed", "publish_conflict", "stage_timeout", "worker_lost", "jev_unavailable", "jev_budget_exceeded", "jev_error",
    ];
    for (const code of codes) {
      expect(JOB_ERROR_TEXT[code]).toMatch(/\w+ \w+/);
      expect(jobErrorText({ code, message: "from the worker" })).toBe(JOB_ERROR_TEXT[code]);
    }
    expect(Object.keys(JOB_ERROR_TEXT).sort()).toEqual([...codes].sort());
  });

  it("points a matching failure at Docker memory", () => {
    expect(jobErrorText({ code: "matching_failed", message: "x" })).toContain("12 GB");
  });

  it("falls back to the worker's message for a code it does not know", () => {
    expect(jobErrorText({ code: "brand_new_code" as JobErrorCode, message: "Something new broke." })).toBe("Something new broke.");
    expect(jobErrorText(null)).toBe("The job failed.");
  });

  it("shows an API error's own message for a request that was refused", () => {
    expect(submitErrorText(new ApiError(409, "'forbes' is the name of a benchmark source.", "source_name_taken"))).toBe(
      "'forbes' is the name of a benchmark source.",
    );
    expect(submitErrorText(new TypeError("Failed to fetch"))).toBe("Failed to fetch");
    expect(submitErrorText("odd")).toBe("odd");
  });

  it("gives one reason jobs are unavailable", () => {
    const off = { available: false, reason: "Background jobs are turned off on this server." };
    expect(unavailableReason(caps({ jobs_enabled: false, jobs_available: false, matching: { splink: off, jev: off } }))).toBe(off.reason);
    expect(unavailableReason(caps({ queue_reachable: false, jobs_available: false }))).toBe("The job queue is not reachable.");
    expect(unavailableReason(caps({ workers: 0, jobs_available: false }))).toBe("No worker is running.");
  });
});

describe("idempotency keys", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("makes a key the API accepts, a new one each time", () => {
    const first = newIdempotencyKey();
    expect(first).toMatch(/^[A-Za-z0-9_-]{8,128}$/);
    expect(newIdempotencyKey()).not.toBe(first);
  });

  it("still makes one where crypto.randomUUID is missing", () => {
    vi.stubGlobal("crypto", {});
    expect(newIdempotencyKey()).toMatch(/^[A-Za-z0-9_-]{8,128}$/);
  });
});

describe("source names", () => {
  it("turns a file name into a valid source name", () => {
    expect(defaultSourceName("Acme List 2026.csv")).toBe("acme_list_2026");
    expect(defaultSourceName("  --Ünïcode & Co.--.csv")).toBe("n_code_co");
    expect(defaultSourceName("x".repeat(60) + ".csv")).toBe("x".repeat(40));
    expect(defaultSourceName("***.csv")).toBe("my_source");
    expect(isValidSourceName(defaultSourceName("Weird  name__here!.csv"))).toBe(true);
  });

  it("accepts the API's pattern and refuses the rest", () => {
    for (const good of ["acme", "acme_list", "a1_b2", "x".repeat(40)]) expect(isValidSourceName(good)).toBe(true);
    for (const bad of ["", "Acme", "a__b", "_a", "a_", "a b", "x".repeat(41)]) expect(isValidSourceName(bad)).toBe(false);
  });
});

describe("the mapping form", () => {
  const column = (name: string, suggested: string | null = null) => ({ name, suggested_attribute: suggested });

  it("takes the ID column the preview suggested, else one named like an ID", () => {
    expect(guessIdColumn([column("a"), column("b", "id")])).toBe("b");
    for (const name of ["id", "ID", "Company ID", "company_id", "uid", "Key"]) expect(guessIdColumn([column("name"), column(name)])).toBe(name);
    expect(guessIdColumn([column("Identity"), column("Paid"), column("Name")])).toBe("");
  });

  it("starts from the preview's suggestions and leaves the ID column out", () => {
    const columns = [column("Company ID"), column("Company Name", "name"), column("Land", "country"), column("Notes")];
    expect(initialTargets(columns, "Company ID")).toEqual({ "Company ID": "", "Company Name": "name", Land: "country", Notes: "" });
    expect(initialTargets([column("id", "id"), column("n", "name")], "id")).toEqual({ id: "", n: "name" });
  });

  it("puts the ID first and drops unmapped columns", () => {
    const spec = buildSpec(form({ targets: { "Company ID": "", "Company Name": "name", Notes: "", Country: "country" } }));
    expect(spec).toEqual({
      source_name: "acme_list",
      mappings: [
        { source_column: "Company ID", target_column: "id" },
        { source_column: "Company Name", target_column: "name" },
        { source_column: "Country", target_column: "country" },
      ],
      matching_method: "splink",
      fusion_method: "tuned",
    });
  });

  it("never sends the ID column twice", () => {
    const spec = buildSpec(form({ targets: { "Company ID": "name", "Company Name": "name" } }));
    expect(spec.mappings.filter((mapping) => mapping.source_column === "Company ID")).toHaveLength(1);
  });
});

describe("submitProblem", () => {
  it("is not ready until an ID column is chosen", () => {
    expect(submitProblem(form({ idColumn: "" }), caps())).toBe("Choose the column that holds each company's ID.");
  });

  it("needs another column mapped to an attribute", () => {
    expect(submitProblem(form({ targets: { "Company ID": "", Name: "" } }), caps())).toContain("Map at least one other column");
    expect(submitProblem(form({ idColumn: "Company ID", targets: { "Company ID": "name" } }), caps())).toContain("Map at least one other column");
  });

  it("refuses two columns for one attribute", () => {
    expect(submitProblem(form({ targets: { a: "name", b: "name" } }), caps())).toBe("Two columns are mapped to Name. Each attribute takes one column.");
  });

  it("refuses a source name the API would refuse", () => {
    expect(submitProblem(form({ sourceName: "Not Valid" }), caps())).toContain("The source name is not valid.");
  });

  it("passes a complete form", () => {
    expect(submitProblem(form(), caps())).toBeUndefined();
  });

  it("waits for the server's capabilities before it allows a job", () => {
    expect(submitProblem(form())).toBe("Checking what the server can do…");
  });
});

describe("methods", () => {
  it("drops calibrated fusion when matching becomes Jev", () => {
    expect(normalizeMethods({ matching: "jev", fusion: "calibrated" })).toEqual({ matching: "jev", fusion: "tuned" });
    expect(normalizeMethods({ matching: "splink", fusion: "calibrated" })).toEqual({ matching: "splink", fusion: "calibrated" });
  });

  it("refuses Jev matching with calibrated fusion", () => {
    expect(methodsProblem({ matching: "jev", fusion: "calibrated" }, 10, caps())).toBe(CALIBRATED_AFTER_JEV);
  });

  it("gives the capability's reason for a method that is unavailable", () => {
    const noJev = caps({ fusion: { tuned: ok, calibrated: ok, jev: { available: false, reason: "No Jev key is set on the worker." } } });
    expect(methodsProblem({ matching: "splink", fusion: "jev" }, 10, noJev)).toBe("No Jev key is set on the worker.");
    expect(methodsProblem({ matching: "splink", fusion: "tuned" }, 10, noJev)).toBeUndefined();
  });

  it("caps the rows of a Jev job at the server's limit", () => {
    expect(methodsProblem({ matching: "splink", fusion: "jev" }, 2000, caps())).toBeUndefined();
    expect(methodsProblem({ matching: "splink", fusion: "jev" }, 2001, caps())).toBe("A job that uses Jev takes at most 2,000 rows; this one has 2,001.");
    expect(methodsProblem({ matching: "splink", fusion: "tuned" }, 20_000, caps())).toBeUndefined();
  });
});

describe("the file's limits", () => {
  it("passes a file inside the limits and says which limit a larger one breaks", () => {
    const small = { size: 1000 };
    expect(fileProblem(small, { n_rows: 20_000, n_columns: 50 }, caps())).toBeUndefined();
    expect(fileProblem({ size: 26_214_401 }, { n_rows: 1, n_columns: 2 }, caps())).toBe("The file is larger than 25 MB.");
    expect(fileProblem(small, { n_rows: 20_001, n_columns: 2 }, caps())).toBe("The file has 20,001 rows; a job takes at most 20,000.");
    expect(fileProblem(small, { n_rows: 5, n_columns: 51 }, caps())).toBe("The file has 51 columns; a job takes at most 50.");
    expect(fileProblem({ size: 1e12 }, { n_rows: 1e9, n_columns: 99 })).toBeUndefined();
  });
});

describe("one company", () => {
  it("needs a name and a valid source name", () => {
    expect(entryProblem(emptyEntry(), "single_entry", { matching: "splink", fusion: "tuned" }, caps())).toBe("Type the company's name.");
    expect(entryProblem({ ...emptyEntry(), name: "  " }, "single_entry", { matching: "splink", fusion: "tuned" }, caps())).toBe("Type the company's name.");
    expect(entryProblem({ ...emptyEntry(), name: "Acme" }, "Bad Name", { matching: "splink", fusion: "tuned" }, caps())).toContain("source name");
    expect(entryProblem({ ...emptyEntry(), name: "Acme" }, "single_entry", { matching: "splink", fusion: "tuned" }, caps())).toBeUndefined();
  });

  it("leaves blank fields out of the request", () => {
    expect(buildSingleRequest({ ...emptyEntry(), name: " Acme Corp ", country: "Canada" }, "single_entry", { matching: "splink", fusion: "tuned" })).toEqual({
      source_name: "single_entry",
      entry: { name: "Acme Corp", country: "Canada" },
      matching_method: "splink",
      fusion_method: "tuned",
    });
  });

  it("uses the API's exact limit for every field", () => {
    expect(Object.fromEntries(ENTRY_FIELDS.map((field) => [field.key, field.maxLength]))).toEqual({
      name: 500,
      id: 200,
      founded: 100,
      country: 200,
      city: 200,
      industry: 200,
      assets: 100,
      revenue: 100,
      keypeople: 2000,
    });
  });
});

describe("startPolling", () => {
  afterEach(() => vi.useRealTimers());

  function setup(answers: (call: number) => Job | Error) {
    vi.useFakeTimers();
    const seen: Job[] = [];
    const errors: unknown[] = [];
    let calls = 0;
    let hidden = false;
    let onVisible: () => void = () => {};
    let unsubscribed = false;
    const stop = startPolling<Job>({
      load: async () => {
        const answer = answers(++calls);
        if (answer instanceof Error) throw answer;
        return answer;
      },
      onData: (data) => seen.push(data),
      onError: (error) => errors.push(error),
      isDone: isFinal,
      stopOnError: (error) => error instanceof ApiError && error.status === 404,
      isHidden: () => hidden,
      subscribeVisibility: (listener) => {
        onVisible = listener;
        return () => {
          unsubscribed = true;
        };
      },
    });
    return {
      stop,
      seen,
      errors,
      calls: () => calls,
      unsubscribed: () => unsubscribed,
      hide: (value: boolean) => {
        hidden = value;
        onVisible();
      },
    };
  }

  it("loads at once, then every 2 seconds while the job is going", async () => {
    const poll = setup(() => job());
    await vi.advanceTimersByTimeAsync(0);
    expect(poll.calls()).toBe(1);
    await vi.advanceTimersByTimeAsync(1999);
    expect(poll.calls()).toBe(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(poll.calls()).toBe(2);
    await vi.advanceTimersByTimeAsync(6000);
    expect(poll.calls()).toBe(5);
    poll.stop();
  });

  it("stops at a final state", async () => {
    const poll = setup((call) => (call < 3 ? job() : job({ state: "succeeded", stage: "done", run_id: "r1" })));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(poll.calls()).toBe(3);
    expect(poll.seen.at(-1)?.state).toBe("succeeded");
    expect(poll.unsubscribed()).toBe(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(poll.calls()).toBe(3);
  });

  it("stops at a failed job too", async () => {
    const poll = setup(() => job({ state: "failed", stage: "matching" }));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(poll.calls()).toBe(1);
  });

  it("keeps trying after a network error, and stops for a job that does not exist", async () => {
    const flaky = setup((call) => (call === 2 ? new TypeError("Failed to fetch") : job()));
    await vi.advanceTimersByTimeAsync(6000);
    expect(flaky.calls()).toBe(4);
    expect(flaky.errors).toHaveLength(1);
    flaky.stop();

    const gone = setup(() => new ApiError(404, "No job has this id.", "job_not_found"));
    await vi.advanceTimersByTimeAsync(10_000);
    expect(gone.calls()).toBe(1);
    expect(gone.errors).toHaveLength(1);
  });

  it("waits while the tab is hidden and loads again when it is shown", async () => {
    const poll = setup(() => job());
    await vi.advanceTimersByTimeAsync(0);
    poll.hide(true);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(poll.calls()).toBe(1); // the next load found the tab hidden and paused
    poll.hide(false);
    await vi.advanceTimersByTimeAsync(0);
    expect(poll.calls()).toBe(2);
    await vi.advanceTimersByTimeAsync(2000);
    expect(poll.calls()).toBe(3);
    poll.stop();
  });

  it("does not load at all while the tab starts hidden", async () => {
    vi.useFakeTimers();
    const load = vi.fn(async () => job());
    startPolling<Job>({ load, onData: () => {}, onError: () => {}, isDone: isFinal, isHidden: () => true, subscribeVisibility: () => () => {} });
    await vi.advanceTimersByTimeAsync(10_000);
    expect(load).not.toHaveBeenCalled();
  });

  it("stops when asked, and ignores an answer that arrives afterwards", async () => {
    vi.useFakeTimers();
    let resolve: (value: Job) => void = () => {};
    const onData = vi.fn();
    const load = vi.fn(() => new Promise<Job>((done) => (resolve = done)));
    const stop = startPolling<Job>({ load, onData, onError: () => {}, isDone: isFinal, isHidden: () => false, subscribeVisibility: () => () => {} });
    await vi.advanceTimersByTimeAsync(0);
    stop();
    resolve(job());
    await vi.advanceTimersByTimeAsync(10_000);
    expect(onData).not.toHaveBeenCalled();
    expect(load).toHaveBeenCalledTimes(1);
  });

  it("never has two requests in flight", async () => {
    vi.useFakeTimers();
    let open = 0;
    let most = 0;
    const load = async () => {
      most = Math.max(most, ++open);
      await new Promise((done) => setTimeout(done, 5000)); // slower than the interval
      open--;
      return job();
    };
    const stop = startPolling<Job>({ load, onData: () => {}, onError: () => {}, isDone: isFinal, isHidden: () => false, subscribeVisibility: () => () => {} });
    await vi.advanceTimersByTimeAsync(30_000);
    stop();
    expect(most).toBe(1);
  });
});
