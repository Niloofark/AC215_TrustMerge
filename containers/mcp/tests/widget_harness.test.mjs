import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const jobId = "0123456789abcdef";
const extract = {
  kind: "extract",
  fields: [{ field: "name", value: "Air Canada", quote: "Air Canada" }],
};
const done = {
  kind: "update",
  job_id: jobId,
  stage: "done",
  finished: true,
  run_id: "run",
  record: {
    name: "Air Canada",
    conflicts: ["revenue"],
    values: [
      {
        attribute: "revenue",
        value: "16100000000",
        status: "accepted",
        confidence: 0.9,
        conflict: true,
        candidates: [{ source: "forbes", value: "16000000000" }],
      },
      { attribute: "city", value: "Montreal", status: "unresolved", confidence: null, candidates: [] },
    ],
  },
};

class Element {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.textContent = "";
    this.value = "";
    this.id = "";
    this.disabled = false;
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes) {
    this.children = nodes;
  }
}

async function boot({ send = async () => ({}), tool = async () => ({ isError: true }) } = {}) {
  const card = new Element("main");
  card.id = "card";
  const elements = [card];
  const document = {
    querySelector: (selector) => elements.find((node) => "#" + node.id === selector),
    createElement(tag) {
      const node = new Element(tag);
      elements.push(node);
      return node;
    },
  };
  const handlers = new Map();
  class App {
    addEventListener(name, handler) {
      handlers.set(name, handler);
    }

    async connect() {}
    async sendMessage(value) { return send(value); }
    async callServerTool(value) { return tool(value); }
  }

  const cardFile = new URL("../src/trustmerge_mcp/widget/company_card.html", import.meta.url);
  const html = fs.readFileSync(cardFile, "utf8");
  const source = html.match(/<script type="module">([\s\S]*)<\/script>/)[1].replace(/import .*;\n/, "");
  const context = vm.createContext({ App, document, setTimeout });
  await vm.runInContext("(async () => {" + source + "})()", context);
  return {
    card,
    control(id) {
      return elements.find((node) => node.id === id);
    },
    show(data) {
      handlers.get("toolresult")({ data: { structuredContent: data } });
    },
  };
}

function text(node) {
  return [node.textContent, ...node.children.flatMap(text)].join(" ");
}

test("finished polling renders values, status, conflicts, and candidates", async () => {
  const { card, show } = await boot({ tool: async () => ({ structuredContent: done }) });
  show({ ...done, finished: false, stage: "matching", card_polls: true });
  await new Promise((resolve) => setTimeout(resolve, 0));
  for (const value of [
    "Air Canada", "revenue", "16100000000", "accepted", "90%", "Conflict", "forbes",
    "16000000000", "Conflicts: revenue", "Not scored",
  ]) {
    assert.match(text(card), new RegExp(value));
  }
});

test("Confirm sends structured fields once and copies only the job ID after chat refuses", async () => {
  const toolCalls = [];
  const chatMessages = [];
  const { card, control, show } = await boot({
    tool: async (call) => {
      toolCalls.push(JSON.parse(JSON.stringify(call)));
      return { structuredContent: { job_id: jobId } };
    },
    send: async (payload) => {
      chatMessages.push(payload.content[0].text);
      return { isError: true };
    },
  });
  show(extract);
  const confirm = control("confirm");
  await confirm.onclick();
  await confirm.onclick();
  assert.equal(confirm.disabled, true);
  assert.deepEqual(toolCalls, [{ name: "update_company", arguments: { fields: { name: "Air Canada" } } }]);
  assert.deepEqual(chatMessages, ["TrustMerge started update " + jobId + ". Check its status."]);
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.match(text(card), new RegExp(jobId));
});

test("a refused Confirm shows an error and sends no company data to chat", async () => {
  const { card, control, show } = await boot({
    send() { assert.fail("A refused tool call must not send a chat message"); },
  });
  show(extract);
  await control("confirm").onclick();
  assert.equal(control("confirm").disabled, false);
  assert.match(text(card), /TrustMerge could not start this update/);
});

test("Cancel and Approve each show their own copyable message when refused", async () => {
  const { card, control, show } = await boot({ send: async () => ({ isError: true }) });
  show(extract);
  await control("cancel").onclick();
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.match(text(card), /Do not update TrustMerge with these values/);

  show(done);
  await control("approve").onclick();
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.match(text(card), /Approved\. Write this TrustMerge record/);
});
