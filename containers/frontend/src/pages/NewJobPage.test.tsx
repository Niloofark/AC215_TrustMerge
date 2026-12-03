import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type SourcePreview } from "../api/client";
import type { Capabilities } from "../api/jobs";
import { MethodPicker } from "../components/MethodPicker";
import { useApi } from "../utils/hooks";
import { rememberPendingFile, type Methods } from "../utils/jobs";
import { JobSubmitError, NewJobPage } from "./NewJobPage";

vi.mock("../utils/hooks", () => ({ useApi: vi.fn() }));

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
const unavailable = (reason: string) => ({ available: false, reason });

function preview(columns: [string, string | null][], override: Partial<SourcePreview> = {}): SourcePreview {
  return {
    filename: "Acme List.csv",
    n_rows: 30,
    n_columns: columns.length,
    columns: columns.map(([name, suggested]) => ({ name, non_empty: 30, sample_values: ["a", "b", "c"], suggested_attribute: suggested, score: suggested ? 0.9 : 0 })),
    unmapped_required: [],
    ...override,
  };
}
const FILE = new File(["Company ID,Company Name,Country\n1,Acme,Canada\n"], "Acme List.csv", { type: "text/csv" });
const WITH_ID = preview([["Company ID", null], ["Company Name", "name"], ["Country", "country"], ["Notes", null]]);
const WITHOUT_ID = preview([["Reference", null], ["Company Name", "name"], ["Country", "country"]]);

function render(
  state: { file?: File; preview?: SourcePreview } | undefined,
  data: { caps?: Capabilities; loading?: boolean; error?: string } = { caps: caps() },
  search = "",
): string {
  vi.mocked(useApi).mockReset();
  vi.mocked(useApi).mockReturnValue({ data: data.caps, loading: data.loading ?? false, error: data.error, reload: () => {} });
  if (state?.file && state.preview) rememberPendingFile(state.file, state.preview);
  return renderToStaticMarkup(
    <MemoryRouter initialEntries={[{ pathname: "/jobs/new", search }]}>
      <Routes>
        <Route path="/jobs/new" element={<NewJobPage />} />
      </Routes>
    </MemoryRouter>,
  ).replaceAll("&#x27;", "'");
}

/** One method's radio input, to read whether it is checked or disabled. */
const radio = (html: string, name: string, value: string) =>
  new RegExp(`<input[^>]*name="${name}"[^>]*value="${value}"[^>]*/>`).exec(html)?.[0] ?? "";

/** The submit button's markup, to read whether it is disabled. */
const submit = (html: string) => /<button[^>]*type="submit"[^>]*>Start the job<\/button>/.exec(html)?.[0] ?? "";

beforeEach(() => vi.mocked(useApi).mockReset());

describe("NewJobPage before it can show the form", () => {
  it("says it is checking the job queue", () => {
    const html = render(undefined, { loading: true });
    expect(html).toContain("Checking the job queue…");
    expect(html).not.toContain("Start the job");
  });

  it("shows a load error when the capabilities can't be read", () => {
    const html = render(undefined, { error: "Request failed with status 500" });
    expect(html).toContain("Could not load what the server can do: Request failed with status 500");
  });

  it("shows only the reason, with no form, when jobs are not available", () => {
    const off = unavailable("No worker is running.");
    const html = render({ file: FILE, preview: WITH_ID }, { caps: caps({ workers: 0, jobs_available: false, matching: { splink: off, jev: off } }) });
    expect(html).toContain("Running the pipeline from the app is off. No worker is running.");
    expect(html).not.toContain("Start the job");
    expect(html).not.toContain('role="tablist"');
  });
});

describe("NewJobPage, CSV file tab", () => {
  it("asks for a file when it was opened without one, and says the limits", () => {
    const html = render(undefined);
    expect(html).toContain('type="file"');
    expect(html).toContain("Up to 25 MB, 20,000 rows and 50 columns.");
    expect(html).not.toContain("Start the job");
  });

  it("is the selected tab by default, with the tabs named for what they run", () => {
    const html = render(undefined);
    expect(html).toContain('aria-selected="true" aria-controls="job-form" class="tab is-selected">CSV file');
    expect(html).toContain('aria-selected="false" aria-controls="job-form" class="tab">One company');
  });

  it("keeps submit off until an ID column is mapped", () => {
    const html = render({ file: FILE, preview: WITHOUT_ID });
    expect(submit(html)).toContain('disabled=""');
    expect(html).toContain("Choose the column that holds each company's ID.");
    expect(html).toContain("Choose the ID column…");
  });

  it("turns submit on once the ID column is known", () => {
    const html = render({ file: FILE, preview: WITH_ID });
    expect(submit(html)).not.toContain("disabled");
    expect(html).not.toContain("Choose the column that holds each company's ID.");
    expect(html).toContain("<strong>Company ID</strong>");
  });

  it("prefills the mapping table from the preview and drops the rest", () => {
    const html = render({ file: FILE, preview: WITH_ID });
    expect(html).toContain('<option value="name" selected="">Name</option>');
    expect(html).toContain('<option value="country" selected="">Country</option>');
    expect(html).toContain("2 columns are mapped to an attribute.");
    expect(html).toContain("Columns left as &quot;Not mapped&quot; are dropped");
    expect(html).toContain("Not mapped (dropped)");
  });

  it("names the source after the file", () => {
    expect(render({ file: FILE, preview: WITH_ID })).toContain('value="acme_list"');
  });

  it("keeps submit off for a file over the row limit, and says so", () => {
    const big = preview([["Company ID", null], ["Company Name", "name"]], { n_rows: 20_001 });
    const html = render({ file: FILE, preview: big });
    expect(submit(html)).toContain('disabled=""');
    expect(html).toContain("The file has 20,001 rows; a job takes at most 20,000.");
  });

  it("offers to choose another file", () => {
    expect(render({ file: FILE, preview: WITH_ID })).toContain("Choose another file");
  });
});

describe("NewJobPage, public demo", () => {
  it("links to the job form from the public review site", () => {
    const url = "https://jobs.example.org/jobs/new";
    const html = render(undefined, { caps: caps({ jobs_available: false, job_form_url: url }) });
    expect(html).toContain(`href="${url}">Open job form`);
  });

  it("explains how to reopen your job and when records expire", () => {
    const html = render(undefined, { caps: caps({ browser_jobs: true }) });
    expect(html).toContain("Use this browser to reopen your job");
    expect(html).toContain("Uploads and results expire after 30 days.");
  });
});

describe("NewJobPage, One company tab", () => {
  it("shows the entry form and keeps submit off until there is a name", () => {
    const html = render(undefined, { caps: caps() }, "?kind=company");
    expect(html).toContain("Company name (required)");
    for (const label of ["Company ID", "Founded", "Country", "City", "Industry", "Assets", "Revenue", "Key people"]) expect(html).toContain(label);
    expect(submit(html)).toContain('disabled=""');
    expect(html).toContain("Type the company&#x27;s name.".replaceAll("&#x27;", "'"));
    expect(html).toContain('value="single_entry"');
    expect(html).toContain('aria-selected="true" aria-controls="job-form" class="tab is-selected">One company');
  });
});

describe("NewJobPage, Paste text tab", () => {
  it("shows the tab only when both jobs and text reading are available", () => {
    const available = render(undefined, { caps: caps({ extract: { available: true, reason: null, model: "test", max_chars: 20_000 } }) }, "?kind=text");
    expect(available).toContain('aria-selected="true" aria-controls="job-form" class="tab is-selected">Paste text');
    expect(available).toContain("The text you paste is sent to Google's Gemini model on Vertex AI to read it.");
    const unavailable = render(undefined, { caps: caps() }, "?kind=text");
    expect(unavailable).not.toContain(">Paste text</button>");
    expect(unavailable).toContain("Reading pasted text is turned off on this server.");
    expect(unavailable).not.toContain('textarea');
    expect(unavailable).toContain('aria-selected="true" aria-controls="job-form" class="tab is-selected">CSV file');
    expect(unavailable).toContain('aria-selected="false" aria-controls="job-form" class="tab">One company');
  });
});

describe("MethodPicker", () => {
  const value: Methods = { matching: "splink", fusion: "tuned" };
  const picker = (capabilities: Capabilities | undefined, methods: Methods = value) =>
    renderToStaticMarkup(<MethodPicker capabilities={capabilities} value={methods} onChange={() => {}} />);

  it("offers every method and checks the defaults", () => {
    const html = picker(caps());
    for (const label of ["Splink", "Tuned rules", "Calibrated model"]) expect(html).toContain(label);
    expect(radio(html, "matching-method", "splink")).toContain('checked=""');
    expect(radio(html, "fusion-method", "tuned")).toContain('checked=""');
    expect(radio(html, "matching-method", "jev")).not.toContain('checked=""');
    expect(html).not.toContain('disabled=""');
    expect(html).not.toContain("OpenRouter");
  });

  it("disables a method the server can't run and shows its reason", () => {
    const html = picker(caps({ fusion: { tuned: ok, calibrated: unavailable("The calibrated model is not on the worker."), jev: unavailable("No Jev key is set on the worker.") }, matching: { splink: ok, jev: unavailable("Jev is turned off on the worker.") } }));
    expect(radio(html, "fusion-method", "calibrated")).toContain('disabled=""');
    expect(radio(html, "fusion-method", "jev")).toContain('disabled=""');
    expect(radio(html, "matching-method", "jev")).toContain('disabled=""');
    expect(html).toContain("The calibrated model is not on the worker.");
    expect(html).toContain("No Jev key is set on the worker.");
    expect(html).toContain("Jev is turned off on the worker.");
    expect(radio(html, "matching-method", "splink")).not.toContain("disabled");
    expect(radio(html, "fusion-method", "tuned")).not.toContain("disabled");
  });

  it("disables every method until the server has answered", () => {
    const html = picker(undefined);
    expect(html.match(/disabled=""/g)).toHaveLength(5);
    expect(html).toContain("Checking what the server can do…");
  });

  it("shows the data notice and the row cap when Jev is chosen", () => {
    const jevChosen: Methods[] = [{ matching: "jev", fusion: "tuned" }, { matching: "splink", fusion: "jev" }];
    for (const methods of jevChosen) {
      const html = picker(caps(), methods);
      expect(html).toContain("Jev sends mapped company fields and benchmark records to OpenRouter.");
      expect(html).toContain("Each run has a spending cap");
      expect(html).toContain("A job that uses Jev takes up to 2,000 rows.");
      expect(html).toContain('role="note"');
    }
  });

  it("disables calibrated fusion after Jev matching and says why", () => {
    const html = picker(caps(), { matching: "jev", fusion: "tuned" });
    expect(radio(html, "fusion-method", "calibrated")).toContain('disabled=""');
    expect(html).toContain("The calibrated model was trained on Splink scores");
  });
});

describe("JobSubmitError", () => {
  const show = (error: unknown) => renderToStaticMarkup(<JobSubmitError error={error} />).replaceAll("&#x27;", "'");

  it("shows the API's message for each error code", () => {
    const refusals: [string, string, string][] = [
      ["source_name_taken", "409", "'forbes' is the name of a benchmark source. Choose another source name."],
      ["id_duplicate", "422", "Rows 1 and 3 have the same ID."],
      ["method_unavailable", "503", "Fusion with jev is not available: No Jev key is set on the worker."],
      ["queue_unavailable", "503", "The job queue is not reachable. Try again in a moment."],
      ["file_too_large", "413", "The file is larger than 25 MB."],
    ];
    for (const [code, status, message] of refusals) {
      const html = show(new ApiError(Number(status), message, code));
      expect(html).toContain('role="alert"');
      expect(html).toContain("The job did not start.");
      expect(html).toContain(message);
    }
  });

  it("shows the text of a network error", () => {
    expect(show(new TypeError("Failed to fetch"))).toContain("Failed to fetch");
  });
});

it("opens the built-in Jev demo by default when available and keeps the upload routes", () => {
  const data = { caps: caps({ jev_demo: true }) };
  expect(render(undefined, data)).toContain('aria-label="Run the Jev demo"');
  expect(render(undefined, data, "?kind=file")).toContain('type="file"');
  const unavailableText = render(undefined, data, "?kind=text");
  expect(unavailableText).toContain('type="file"');
  expect(unavailableText).not.toContain('aria-label="Run the Jev demo"');
  expect(render({ file: FILE, preview: WITH_ID }, data)).toContain("Acme List.csv");
  expect(render(undefined, data, "?kind=company")).toContain('aria-label="Run the pipeline with one company"');
});

it("starts public company jobs and eligible CSVs with Jev and keeps the fixed example available", () => {
  const data = { caps: caps({ browser_jobs: true, jev_demo: true }) };
  const company = render(undefined, data);
  expect(company).toContain('aria-label="Run the pipeline with one company"');
  const file = render({ file: FILE, preview: WITH_ID }, data);
  for (const html of [company, file]) {
    expect(radio(html, "matching-method", "jev")).toContain('checked=""');
    expect(radio(html, "fusion-method", "jev")).toContain('checked=""');
    expect(html).toContain("up to US$0.25 per job");
  }
  const large = render({ file: FILE, preview: { ...WITH_ID, n_rows: 2001 } }, data);
  expect(radio(large, "matching-method", "splink")).toContain('checked=""');
  expect(radio(large, "fusion-method", "tuned")).toContain('checked=""');
  const longRows = new File([new Uint8Array(7_200_000)], "long-rows.csv", { type: "text/csv" });
  const costly = render({ file: longRows, preview: WITH_ID }, data);
  expect(costly).toContain("This CSV may exceed the public Jev budget.");
  expect(radio(costly, "matching-method", "splink")).toContain('checked=""');
  expect(radio(costly, "fusion-method", "tuned")).toContain('checked=""');
  expect(radio(costly, "fusion-method", "jev")).not.toContain("disabled");
  expect(render(undefined, data, "?kind=demo")).toContain('aria-label="Run the Jev demo"');
});
