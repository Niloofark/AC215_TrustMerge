import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.textContent = ""; this.value = ""; this.id = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
}

function boot({ send, poll }) {
  const card = new Element("main"); card.id = "card";
  const all = [card];
  const document = { querySelector: (selector) => all.find((x) => `#${x.id}` === selector), createElement: (tag) => { const e = new Element(tag); all.push(e); return e; } };
  class App {
    static instance;
    constructor() { App.instance = this; this.handlers = {}; }
    addEventListener(name, handler) { this.handlers[name] = handler; }
    async connect() {}
    async sendMessage(value) { return send(value); }
    async callServerTool(value) { return poll(value); }
  }
  const cardFile = new URL("../src/trustmerge_mcp/widget/company_card.html", import.meta.url);
  let source = fs.readFileSync(cardFile, "utf8");
  source = source.match(/<script type="module">([\s\S]*)<\/script>/)[1].replace(/import .*;\n/, "");
  const context = vm.createContext({ App, document, Map, JSON, Date, Error, Promise, setTimeout });
  return vm.runInContext(`(async()=>{${source}})()`, context).then(() => ({ card, all, app: App.instance }));
}

function text(node) { return [node.textContent, ...node.children.flatMap(text)].join(" "); }
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test("finished polling renders values, status, conflicts, and candidates", async () => {
  const done = { kind: "update", job_id: "0123456789abcdef", stage: "done", finished: true, run_id: "run", record: { name: "Air Canada", conflicts: ["revenue"], values: [{ attribute: "revenue", value: "16100000000", status: "accepted", confidence: 0.9, conflict: true, candidates: [{ source: "forbes", value: "16000000000" }] }] } };
  const { card, app } = await boot({ send: async () => ({}), poll: async () => ({ structuredContent: done }) });
  await app.handlers.toolresult({ data: { structuredContent: { ...done, finished: false, stage: "matching", card_polls: true } } });
  await settle();
  const rendered = text(card);
  for (const value of ["Air Canada", "revenue", "16100000000", "accepted", "90%", "conflict", "forbes", "16000000000", "Conflicts: revenue"]) assert.match(rendered, new RegExp(value));
});

test("resolved send errors leave copyable fallback for every action", async () => {
  const sent = []; const { card, all, app } = await boot({ send: async (value) => { sent.push(value); return { isError: true }; }, poll: async () => ({ isError: true }) });
  const extract = { kind: "extract", fields: [{ field: "name", value: "Air Canada", quote: "Air Canada" }] };
  await app.handlers.toolresult({ data: { structuredContent: extract } });
  await settle();
  for (const id of ["confirm", "cancel"]) await all.find((x) => x.id === id).onclick();
  await app.handlers.toolresult({ data: { structuredContent: { kind: "update", job_id: "0123456789abcdef", finished: true, record: { name: "Air Canada", conflicts: [], values: [] } } } });
  await settle();
  await all.find((x) => x.id === "approve").onclick();
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.equal(sent.some((item) => JSON.stringify(item).includes("Air Canada")), false);
});
