import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, buildQuery, decisionLogUrl, errorCode, errorMessage, exportCsvUrl, readScores } from "./client";

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("buildQuery", () => {
  it("skips empty values and encodes the rest", () => {
    expect(
      buildQuery({ status: "needs_review", reviewed: false, threshold: 0.8, attribute: "", q: undefined, offset: 0 }),
    ).toBe("?status=needs_review&reviewed=false&threshold=0.8&offset=0");
    expect(buildQuery({ q: "AT&T Inc" })).toBe("?q=AT%26T+Inc");
    expect(buildQuery({ q: null })).toBe("");
  });
});

describe("errorMessage", () => {
  it("reads FastAPI string and validation details", () => {
    expect(errorMessage(404, { detail: "run 'nope' not found" })).toBe("run 'nope' not found");
    expect(
      errorMessage(422, { detail: [{ msg: "Input should be less than or equal to 1" }, { msg: "Field required" }] }),
    ).toBe("Input should be less than or equal to 1; Field required");
    expect(errorMessage(502, null)).toBe("Request failed with status 502");
  });

  it("reads a job route's detail object: its message, and the failing fields of a request that is not valid", () => {
    expect(errorMessage(503, { detail: { code: "jobs_disabled", message: "Background jobs are turned off on this server." } })).toBe(
      "Background jobs are turned off on this server.",
    );
    expect(
      errorMessage(422, {
        detail: {
          code: "request_invalid",
          message: "The request is not valid.",
          errors: [{ loc: ["body", "entry", "name"], msg: "Field required", type: "missing" }, { loc: ["query", "limit"], msg: "bad", type: "x" }],
        },
      }),
    ).toBe("The request is not valid. name: Field required; limit: bad");
  });

  it("falls back to the status when the detail object has no message", () => {
    expect(errorMessage(500, { detail: { code: "x" } })).toBe("Request failed with status 500");
    expect(errorMessage(500, { detail: { message: "" } })).toBe("Request failed with status 500");
    expect(errorMessage(500, { detail: null })).toBe("Request failed with status 500");
  });

  it("reads the error code only from a detail object", () => {
    expect(errorCode({ detail: { code: "job_not_found", message: "x" } })).toBe("job_not_found");
    expect(errorCode({ detail: "run not found" })).toBeUndefined();
    expect(errorCode({ detail: [{ msg: "x" }] })).toBeUndefined();
    expect(errorCode(null)).toBeUndefined();
  });

  it("shows the message of the review app's own 429, which nginx answers when a caller sends too many requests", () => {
    expect(errorMessage(429, { detail: "Too many requests; try again in a moment." })).toBe(
      "Too many requests; try again in a moment.",
    );
    // An answer with no JSON body (an older deployment's HTML page) falls back to the status.
    expect(errorMessage(429, null)).toBe("Request failed with status 429");
  });
});

describe("request errors", () => {
  it("carry the code of a job route's error on the ApiError", async () => {
    mockFetch(404, { detail: { code: "job_not_found", message: "No job has this id." } });
    const error = await api.runs().catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, code: "job_not_found", message: "No job has this id." });
  });

  it("have no code for a plain FastAPI error", async () => {
    mockFetch(404, { detail: "run 'nope' not found" });
    const error = await api.runs().catch((caught: unknown) => caught);
    expect(error).toMatchObject({ status: 404, message: "run 'nope' not found" });
    expect((error as ApiError).code).toBeUndefined();
  });
});

describe("api", () => {
  it("requests the review queue with filters as query parameters", async () => {
    const fetchMock = mockFetch(200, { total: 0, offset: 0, limit: 50, items: [] });
    await api.cells("p1_stored", { status: "needs_review", reviewed: false, threshold: 0.8, q: "chase", limit: 50 });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/runs/p1_stored/cells?status=needs_review&reviewed=false&threshold=0.8&q=chase&limit=50",
      undefined,
    );
  });

  it("posts decisions as JSON", async () => {
    const fetchMock = mockFetch(201, { decision_id: "d1" });
    await api.decide("p1_sample", { cell_id: "87ac57ea38.city", action: "edit", value: "Beijing", reviewer: "ana" });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/runs/p1_sample/decisions");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      cell_id: "87ac57ea38.city",
      action: "edit",
      value: "Beijing",
      reviewer: "ana",
    });
  });

  it("throws ApiError with the message in a 429's JSON body", async () => {
    mockFetch(429, { detail: "Too many requests; try again in a moment." });
    const error = await api.summary("p1_sample").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(429);
    expect((error as ApiError).message).toBe("Too many requests; try again in a moment.");
  });

  it("throws ApiError with the server's message", async () => {
    mockFetch(404, { detail: "run 'nope' not found" });
    const error = await api.summary("nope").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 404, message: "run 'nope' not found" });
  });
});

describe("download links", () => {
  it("point at the export endpoints", () => {
    expect(exportCsvUrl("p1_stored", 0.85)).toBe("/api/runs/p1_stored/export.csv?threshold=0.85");
    expect(decisionLogUrl("p1_stored")).toBe("/api/runs/p1_stored/decisions.jsonl");
  });
});

describe("readScores", () => {
  it("returns validation then test, skipping missing splits", () => {
    const scores = {
      test: { overall_accuracy_all_gold: 0.6, per_attribute_accuracy_all_gold: { name: 0.9 } },
      validation: { overall_accuracy_all_gold: 0.54, per_attribute_accuracy_all_gold: { name: 0.89 } },
      train: { overall_accuracy_all_gold: 0.99 }, // not a split the app shows
    };
    expect(readScores(scores)).toEqual([
      { split: "validation", overall: 0.54, perAttribute: { name: 0.89 } },
      { split: "test", overall: 0.6, perAttribute: { name: 0.9 } },
    ]);
    expect(readScores({ test: { overall_accuracy_all_gold: 0.6 } })).toEqual([
      { split: "test", overall: 0.6, perAttribute: {} },
    ]);
    expect(readScores(null)).toEqual([]);
  });
});
