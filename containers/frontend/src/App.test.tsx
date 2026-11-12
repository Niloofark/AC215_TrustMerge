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
});
