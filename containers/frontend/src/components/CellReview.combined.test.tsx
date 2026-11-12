import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Cell } from "../api/client";
import { CellReview } from "./CellReview";

const SMITH = '["Samuel Smith (watchmaker)"]';
const COMBINED = '["Samuel Smith (watchmaker)", "Candace Bradshaw"]';

// Smiths Group: fusion combines DBpedia's and FullContact's founders, as in the validation gold.
const smiths: Cell = {
  cell_id: "smiths.keypeople",
  entity_key: "smiths",
  cluster_id: "c9",
  entity_name: "Smiths Group",
  attribute: "keypeople",
  fused_value: COMBINED,
  confidence: 0.25,
  confidence_source: "agreement",
  support: 0,
  n_sources: 2,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: COMBINED,
  evidence: "0 of 2 sources agree with the selected value.",
  options: [
    { value: COMBINED, sources: ["dbpedia", "fullcontact"], record_ids: ["d9", "f9"], support: 0, share: 0, score: null, is_selected: true },
    { value: SMITH, sources: ["dbpedia"], record_ids: ["d9"], support: 1, share: 0.5, score: null, is_selected: false },
  ],
  candidates: [],
  decision: null,
};

describe("CellReview combined key people", () => {
  it("shows the combined sources with no share, and keeps the share of a single source's list", () => {
    const html = renderToStaticMarkup(
      <CellReview cell={smiths} attributeTitle="Key People" sourceOrder={["dbpedia", "fullcontact"]} threshold={0.75} saving={false} onDecide={() => {}} />,
    );
    expect(html).toContain("merges the dbpedia and fullcontact lists");
    expect(html).toContain('title="No source gives this list whole">–</span>');
    expect(html).not.toContain('class="option-score">2 of 2</span>');
    expect(html).toContain('class="option-score">1 of 2</span>');
  });

  it("shows the names as a list, not as the JSON text the API holds", () => {
    const html = renderToStaticMarkup(
      <CellReview cell={smiths} attributeTitle="Key People" sourceOrder={["dbpedia", "fullcontact"]} threshold={0.75} saving={false} onDecide={() => {}} />,
    );
    expect(html).toContain("Samuel Smith (watchmaker), Candace Bradshaw");
    expect(html).not.toContain("[&quot;");
  });
});

// A-Mobile: dbpedia's label "Telecommunication" is broad, so fusion maps it to a GICS industry.
const aMobile: Cell = {
  cell_id: "a-mobile.industry",
  entity_key: "a-mobile",
  cluster_id: "c3",
  entity_name: "A-Mobile",
  attribute: "industry",
  fused_value: "Diversified Telecommunication Services",
  confidence: 0.1132,
  confidence_source: "model",
  support: 0,
  n_sources: 1,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: "Diversified Telecommunication Services",
  evidence: "dbpedia's label 'Telecommunication' is broad; fusion maps it to this industry, so it doesn't count as agreement.",
  options: [
    { value: "Diversified Telecommunication Services", sources: ["dbpedia"], record_ids: ["d3"], support: 0, share: 0, score: 0.1132, is_selected: true },
  ],
  candidates: [],
  decision: null,
};

const renderCard = (cell: Cell) =>
  renderToStaticMarkup(
    <CellReview cell={cell} attributeTitle="Industry" sourceOrder={["dbpedia", "forbes"]} threshold={0.75} saving={false} onDecide={() => {}} />,
  );

describe("CellReview industry options", () => {
  it("labels a mapped broad label as such, with no count and not as a combined list", () => {
    const html = renderCard(aMobile);
    expect(html).toContain("mapped from dbpedia&#x27;s broader label · fusion&#x27;s pick");
    expect(html).toContain("dbpedia&#x27;s label is broad; fusion maps it to this value, so it doesn&#x27;t count as agreement\">–</span>");
    expect(html).not.toContain("combines");
    expect(html).not.toContain("No source gives this list whole");
  });

  it("leaves a normal option as it was, with how many sources give it", () => {
    const html = renderCard({
      ...aMobile,
      n_sources: 2,
      options: [{ ...aMobile.options[0], value: "Telecommunications", sources: ["dbpedia", "forbes"], support: 2, share: 1, score: null, is_selected: true }],
    });
    expect(html).toContain("dbpedia, forbes · fusion&#x27;s pick");
    expect(html).toContain('class="option-score">2 of 2</span>');
    expect(html).not.toContain("broader label");
  });

  it("leaves an option no source gives as it was", () => {
    const html = renderCard({ ...aMobile, options: [{ ...aMobile.options[0], sources: [], record_ids: [] }] });
    expect(html).toContain("no source · fusion&#x27;s pick");
    expect(html).toContain('class="option-score">0 of 1</span>');
    expect(html).not.toContain("broader label");
  });

  it("says a mixed option has only the source that states the value in agreement, not the broad label beside it", () => {
    // dbpedia's "Telecommunication" is mapped and forbes states the GICS name itself: 1 of 2 sources agree
    const html = renderCard({
      ...aMobile,
      n_sources: 2,
      support: 1,
      confidence: 0.6,
      options: [{ ...aMobile.options[0], sources: ["dbpedia", "forbes"], record_ids: ["d3", "f3"], support: 1, share: 0.5, score: 0.6 }],
    });
    expect(html).toContain("dbpedia, forbes · 1 via a broader label · fusion&#x27;s pick");
    expect(html).toContain('title="1 of 2 sources agree; 1 more gives a broad label that fusion maps to this value">1 of 2</span>');
    expect(html).not.toContain("2 of 2</span>"); // the option's own count; the hint "2 of 2 sources provide a value" is a different fact
    expect(html).not.toContain("combines");
  });
});
