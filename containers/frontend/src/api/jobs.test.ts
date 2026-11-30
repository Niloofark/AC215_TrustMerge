import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./client";
import { jobsApi, type JobSpec } from "./jobs";

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn<typeof fetch>(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
const headersOf = (init?: RequestInit) => new Headers(init?.headers);

afterEach(() => vi.unstubAllGlobals());

describe("jobsApi", () => {
  it("asks what the server can do", async () => {
    const fetchMock = mockFetch(200, { jobs_available: true });
    expect(await jobsApi.capabilities()).toEqual({ jobs_available: true });
    expect(fetchMock).toHaveBeenCalledWith("/api/capabilities", undefined);
  });

  it("lists jobs with paging and a state filter, leaving empty values out", async () => {
    const fetchMock = mockFetch(200, { items: [], total: 0 });
    await jobsApi.list({ limit: 10, offset: 20, state: "failed" });
    await jobsApi.list();
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual(["/api/jobs?limit=10&offset=20&state=failed", "/api/jobs"]);
  });

  it("reads one job by its id", async () => {
    const fetchMock = mockFetch(200, { job_id: "3f9a1c7e5b2d4a60" });
    await jobsApi.get("3f9a1c7e5b2d4a60");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/jobs/3f9a1c7e5b2d4a60");
  });

  it("sends a file and its spec as multipart parts, with the idempotency key", async () => {
    const fetchMock = mockFetch(201, { job_id: "3f9a1c7e5b2d4a60" });
    const spec: JobSpec = {
      source_name: "acme_list",
      mappings: [
        { source_column: "Company ID", target_column: "id" },
        { source_column: "Company Name", target_column: "name" },
      ],
      matching_method: "splink",
      fusion_method: "tuned",
    };
    const file = new File(["Company ID,Company Name\n1,Acme\n"], "acme.csv", { type: "text/csv" });
    await jobsApi.createBatch(file, spec, "key-0123456789");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/jobs/batch");
    expect(init?.method).toBe("POST");
    expect(headersOf(init).get("Idempotency-Key")).toBe("key-0123456789");
    const form = init?.body as FormData;
    expect((form.get("file") as File).name).toBe("acme.csv");
    expect(JSON.parse(form.get("spec") as string)).toEqual(spec);
    expect(headersOf(init).get("Content-Type")).toBeNull(); // the browser adds the multipart boundary
  });

  it("sends one company as JSON with the idempotency key", async () => {
    const fetchMock = mockFetch(201, { job_id: "3f9a1c7e5b2d4a60" });
    const body = { source_name: "single_entry", entry: { name: "Acme" }, matching_method: "splink", fusion_method: "tuned" } as const;
    await jobsApi.createSingle(body, "key-single-0123");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/jobs/single");
    expect(headersOf(init).get("Content-Type")).toBe("application/json");
    expect(headersOf(init).get("Idempotency-Key")).toBe("key-single-0123");
    expect(JSON.parse(init?.body as string)).toEqual(body);
  });

  it("retries a job by posting to its retry path with a key", async () => {
    const fetchMock = mockFetch(201, { job_id: "aaaaaaaaaaaaaaaa" });
    await jobsApi.retry("3f9a1c7e5b2d4a60", "key-retry-0123456");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/jobs/3f9a1c7e5b2d4a60/retry");
    expect(init?.method).toBe("POST");
    expect(headersOf(init).get("Idempotency-Key")).toBe("key-retry-0123456");
  });

  it("throws an ApiError with the API's code and message for a refused job", async () => {
    mockFetch(409, { detail: { code: "source_name_taken", message: "'forbes' is the name of a benchmark source." } });
    const error = await jobsApi.retry("3f9a1c7e5b2d4a60", "key-retry-0123456").catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, code: "source_name_taken", message: "'forbes' is the name of a benchmark source." });
  });
});
