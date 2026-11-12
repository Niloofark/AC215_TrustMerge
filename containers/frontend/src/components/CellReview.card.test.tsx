import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Cell } from "../api/client";
import { useShortcuts } from "../utils/hooks";
import { CellReview } from "./CellReview";

vi.mock("../utils/hooks", () => ({ useShortcuts: vi.fn() }));

const cell: Cell = {
  cell_id: "acme.city",
  entity_key: "acme",
  cluster_id: "c1",
  entity_name: "Acme",
  attribute: "city",
  fused_value: "Boston",
  confidence: 0.4,
  confidence_source: "agreement",
  support: 1,
  n_sources: 3,
  auto_status: "needs_review",
  final_status: "needs_review",
  final_value: "Boston",
  evidence: "1 of 3 sources agree with the selected value.",
  options: [
    { value: "Boston", sources: ["forbes"], record_ids: ["f1"], support: 1, share: 1 / 3, score: null, is_selected: true },
  ],
  candidates: [],
  decision: null,
};

const render = (props: Partial<Parameters<typeof CellReview>[0]> = {}) =>
  renderToStaticMarkup(
    <CellReview cell={cell} attributeTitle="City" sourceOrder={["dbpedia", "forbes", "fullcontact"]} threshold={0.75} saving={false} onDecide={() => {}} {...props} />,
  );

afterEach(() => vi.clearAllMocks());

describe("CellReview wording", () => {
  it("heads the per-option number with how many sources give the value, and shows it as N of M", () => {
    const html = render();
    expect(html).toContain("<span>sources giving it</span>");
    expect(html).not.toContain("share of sources");
    expect(html).toContain('class="option-score">1 of 3</span>');
    expect(html).not.toContain("0.33");
  });

  it("says what each button does, above the buttons", () => {
    const html = render();
    expect(html).toContain(
      "Accept saves the highlighted value. Edit lets you type a correction. Mark unresolved records that no candidate is right. Each saves at once and opens the next value.",
    );
    expect(html.indexOf("Accept saves the highlighted value.")).toBeLessThan(html.indexOf('class="decision-actions"'));
  });

  it("calls the button that records an unresolved decision Mark unresolved", () => {
    const html = render();
    expect(html).toMatch(/<button[^>]*>Mark unresolved<\/button>/);
    expect(html).not.toMatch(/>Unresolved<\/button>/);
  });

  it("shows how many sources provide a value in the evidence, not only in the collapsed details", () => {
    const html = render();
    const evidence = html.slice(html.indexOf('class="evidence"'), html.indexOf("<details"));
    expect(evidence).toContain("3 of 3 sources provide a value.");
  });

  it("reads one source as provides", () => {
    const html = render({ cell: { ...cell, n_sources: 1 }, sourceOrder: ["dbpedia", "forbes", "fullcontact"] });
    expect(html).toContain("1 of 3 sources provides a value.");
  });
});

describe("CellReview keyboard shortcuts", () => {
  it("are off unless the page turns them on", () => {
    render();
    expect(vi.mocked(useShortcuts).mock.calls.at(-1)?.[1]).toBe(false);
  });

  it("do not advertise keys that are off, and do once they are on", () => {
    expect(render()).not.toContain('title="Accept (a)"');
    expect(render({ shortcuts: true })).toContain('title="Accept (a)"');
  });

  it("run when the page turns them on and the card is not saving or editing", () => {
    render({ shortcuts: true });
    expect(vi.mocked(useShortcuts).mock.calls.at(-1)?.[1]).toBe(true);
    render({ shortcuts: true, saving: true });
    expect(vi.mocked(useShortcuts).mock.calls.at(-1)?.[1]).toBe(false);
  });
});
