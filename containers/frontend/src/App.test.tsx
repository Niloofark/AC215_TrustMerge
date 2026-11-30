import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { App } from "./App";

// Effects do not run in a static render, so the pages only show their loading state and no request is sent.
const render = (url: string) =>
  renderToStaticMarkup(
    <MemoryRouter initialEntries={[url]}>
      <App />
    </MemoryRouter>,
  ).replaceAll("&#x27;", "'");

describe("App", () => {
  it("says in one line what TrustMerge does, under the top bar", () => {
    const html = render("/");
    expect(html).toContain(
      "TrustMerge merges company records from Forbes, DBpedia and FullContact into one record per company. Values it is confident about are accepted automatically; you review the rest, then export.",
    );
    expect(html.indexOf("</header>")).toBeLessThan(html.indexOf("TrustMerge merges company records"));
  });

  it("names the first step Sources", () => {
    const html = render("/?run=calibrated");
    expect(html).toContain(">1. Sources</a>");
    expect(html).not.toContain("Upload sources");
  });

  it("describes the upload box by what it does", () => {
    const html = render("/");
    expect(html).toContain("Preview another source (CSV)");
    expect(html).toContain("Shows how its columns would map to the schema. It does not add the source to this run or start the pipeline.");
    expect(html).not.toContain("Upload another source");
  });

  it("shows nothing about jobs on the Sources page until the server has said what it can do", () => {
    const html = render("/");
    expect(html).not.toContain("Running the pipeline from the app is off");
    expect(html).not.toContain("One company");
    expect(html).not.toContain("Recent jobs");
  });

  it("has a page to start a job at /jobs/new", () => {
    const html = render("/jobs/new");
    expect(html).toContain("<h1 id=\"new-job-title\" class=\"head-summary\">Run the pipeline</h1>");
    expect(html).toContain("Checking the job queue…");
  });

  it("has a page for one job at /jobs/<id>, which loads it from the address", () => {
    const html = render("/jobs/3f9a1c7e5b2d4a60");
    expect(html).toContain("Job 3f9a1c7e");
    expect(html).toContain("Loading the job…");
  });

  it("keeps the review steps off on the job pages, which belong to no run yet", () => {
    const html = render("/jobs/3f9a1c7e5b2d4a60");
    expect(html).toContain('aria-disabled="true">2. Review uncertain cases');
    expect(html).toContain('aria-disabled="true">3. Export consolidated data');
  });
});
