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
        { field: "name", value: "Acme", quote: "Acme is a Canadian company.", start: 0, end: 4 },
        { field: "country", value: "Canada", quote: "Acme is a Canadian company.", start: 10, end: 16 },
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
    await click([...host.querySelectorAll("button")].find((button) => button.textContent === "Read the text") as HTMLButtonElement);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/extract");
    expect(host.textContent).toContain("From the text: “Acme is a Canadian company.”");
    expect(field("Company ID").value).toBe("web-0123456789");
    expect(field("Source name").value).toBe("web_text");

    await change(field("Company name (required)"), "Acme Holdings");
    await change(field("Country"), "");
    expect(host.textContent).toContain("Edited");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await click([...host.querySelectorAll("button")].find((button) => button.textContent === "Start the job") as HTMLButtonElement);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/jobs/single");
    const init = fetchMock.mock.calls[1][1];
    expect(JSON.parse(init?.body as string)).toMatchObject({ source_name: "web_text", entry: { id: "web-0123456789", name: "Acme Holdings" } });
    expect(JSON.parse(init?.body as string).entry).not.toHaveProperty("country");
  });
});
