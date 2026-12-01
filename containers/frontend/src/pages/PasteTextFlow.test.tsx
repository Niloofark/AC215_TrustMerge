// @vitest-environment happy-dom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Capabilities } from "../api/jobs";
import { useApi } from "../utils/hooks";
import { NewJobPage } from "./NewJobPage";

declare global {
  var IS_REACT_ACT_ENVIRONMENT: boolean | undefined;
}

vi.mock("../utils/hooks", () => ({ useApi: vi.fn() }));

const ok = { available: true, reason: null };
const capabilities: Capabilities = {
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
  extract: { available: true, reason: null, model: "test", max_chars: 20_000 },
};

let host: HTMLDivElement;
let root: Root;

function field(label: string): HTMLInputElement {
  const labelElement = [...host.querySelectorAll("label")].find((element) => element.querySelector("span")?.textContent === label);
  const input = labelElement?.querySelector("input");
  if (!(input instanceof HTMLInputElement)) throw new Error(`No input for ${label}`);
  return input;
}

async function change(control: HTMLInputElement | HTMLTextAreaElement, value: string) {
  await act(async () => {
    const prototype = control instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(prototype, "value")?.set?.call(control, value);
    control.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

async function click(button: HTMLButtonElement) {
  await act(async () => {
    button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await Promise.resolve();
  });
}

function button(text: string): HTMLButtonElement {
  const result = [...host.querySelectorAll("button")].find((element) => element.textContent === text);
  if (!(result instanceof HTMLButtonElement)) throw new Error(`No ${text} button`);
  return result;
}

beforeEach(async () => {
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  vi.mocked(useApi).mockReturnValue({ data: capabilities, loading: false, error: undefined, reload: () => {} });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => {
    root.render(<MemoryRouter initialEntries={["/jobs/new?kind=text"]}><Routes><Route path="/jobs/new" element={<NewJobPage />} /></Routes></MemoryRouter>);
  });
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.mocked(useApi).mockReset();
});

describe("Paste text job flow", () => {
  it("reads text into evidence, permits edits and clears, and starts a job only after Start the job", async () => {
    const extracted = {
      suggested_id: "web-0123456789",
      fields: [
        { field: "name", value: "Acme", quote: '<img src=x onerror="bad()">Acme', start: 0, end: 4 },
        { field: "country", value: "Canada", quote: "Acme is a Canadian company.", start: 10, end: 16 },
        { field: "assets", value: "$2.1 billion", number: "2100000000", quote: "Acme has $2.1 billion in assets.", start: 17, end: 28 },
        { field: "revenue", value: "US$ 450 million", number: "450000000", quote: "Acme earns US$ 450 million.", start: 29, end: 40 },
        { field: "keypeople", value: "Ada Lovelace; Grace Hopper", quote: "Ada Lovelace and Grace Hopper lead Acme.", start: 41, end: 52 },
      ],
      dropped: [],
      model: "test",
      text_chars: 28,
    };
    const fetchMock = vi.fn<typeof fetch>(async (url) => {
      if (url === "/api/extract") return new Response(JSON.stringify(extracted), { status: 200 });
      if (url === "/api/jobs/single") return new Response(JSON.stringify({ job_id: "3f9a1c7e5b2d4a60" }), { status: 201 });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const text = host.querySelector("textarea");
    if (!(text instanceof HTMLTextAreaElement)) throw new Error("No pasted-text box");
    await change(text, "Acme is a Canadian company.");
    await click(button("Read the text"));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/extract");
    expect(host.textContent).toContain('From the text: “<img src=x onerror="bad()">Acme”');
    expect(host.textContent).toContain("From the text: “Acme is a Canadian company.”");
    expect(host.textContent).toContain("From the text: “Acme has $2.1 billion in assets.”");
    expect(host.textContent).toContain("From the text: “Acme earns US$ 450 million.”");
    expect(host.textContent).toContain("From the text: “Ada Lovelace and Grace Hopper lead Acme.”");
    expect(host.querySelector('img[src="x"]')).toBeNull();
    expect(field("Company ID").value).toBe("web-0123456789");
    expect(field("Source name").value).toBe("web_text");
    expect(field("Assets").value).toBe("2100000000");
    expect(field("Revenue").value).toBe("450000000");
    expect(field("Key people").value).toBe("Ada Lovelace; Grace Hopper");
    expect(host.textContent).toContain("Read as 2100000000");
    expect(host.textContent).toContain("Read as 450000000");
    expect(host.textContent).toContain("Separate names with ;");

    await change(field("Assets"), "2100000000 ");
    expect(host.textContent).not.toContain("Edited");
    expect(host.textContent).toContain("Read as 2100000000");
    await change(field("Revenue"), "");
    expect(host.textContent).not.toContain("Read as 450000000");
    await change(field("Company name (required)"), "Acme Holdings");
    await change(field("Country"), "");
    expect(host.textContent).toContain("Edited");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await click(button("Start the job"));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/jobs/single");
    const init = fetchMock.mock.calls[1][1];
    expect(JSON.parse(init?.body as string)).toMatchObject({ source_name: "web_text", entry: { id: "web-0123456789", name: "Acme Holdings" } });
    expect(JSON.parse(init?.body as string).entry).not.toHaveProperty("country");
  });

  it.each([
    ["extract_disabled", 503, "Reading pasted text is turned off on this server."],
    ["text_too_long", 413, "The text has more than 20,000 characters. Paste a shorter part."],
    ["extract_rate_limited", 429, "Too many requests to read text. Try again in a minute."],
    ["extract_failed", 502, "The text could not be read. Try again, or fill in the form by hand."],
  ])("shows the extract API's own %s message", async (code, status, message) => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>(async () => new Response(JSON.stringify({ detail: { code, message } }), { status })));
    const text = host.querySelector("textarea");
    if (!(text instanceof HTMLTextAreaElement)) throw new Error("No pasted-text box");
    await change(text, "Acme");
    await click(button("Read the text"));
    expect(host.textContent).toContain(`Could not read the text: ${message}`);
  });

  it("leaves an unsupported amount blank and blocks edits with an invalid number", async () => {
    const extracted = {
      suggested_id: "web-0123456789",
      fields: [
        { field: "name", value: "Acme", quote: "Acme", start: 0, end: 4 },
        { field: "assets", value: "500", number: null, quote: "Acme has CAD 500 in assets.", start: 0, end: 27 },
      ],
      dropped: [],
      model: "test",
      text_chars: 36,
    };
    const fetchMock = vi.fn<typeof fetch>(async (url) => {
      if (url === "/api/extract") return new Response(JSON.stringify(extracted), { status: 200 });
      if (url === "/api/jobs/single") return new Response(JSON.stringify({ job_id: "3f9a1c7e5b2d4a60" }), { status: 201 });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const text = host.querySelector("textarea");
    if (!(text instanceof HTMLTextAreaElement)) throw new Error("No pasted-text box");
    await change(text, "Acme has CAD 500 in assets.");
    await click(button("Read the text"));

    expect(field("Assets").value).toBe("");
    expect(host.textContent).toContain("From the text: “Acme has CAD 500 in assets.”");
    expect(host.textContent).toContain("Enter a plain number if you can verify the amount.");
    expect(button("Start the job").disabled).toBe(false);

    await change(field("Assets"), "CAD 500");
    expect(host.textContent).toContain("This value is not a plain number. Edit it before starting the job.");
    expect(button("Start the job").disabled).toBe(true);
    await click(button("Start the job"));
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await change(field("Assets"), "");
    expect(host.textContent).not.toContain("This value is not a plain number. Edit it before starting the job.");
    expect(button("Start the job").disabled).toBe(false);

    await change(field("Assets"), "2,100,000,000");
    expect(host.textContent).not.toContain("This value is not a plain number. Edit it before starting the job.");
    await click(button("Start the job"));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(JSON.parse(fetchMock.mock.calls[1][1]?.body as string).entry.assets).toBe("2,100,000,000");
  });
});
