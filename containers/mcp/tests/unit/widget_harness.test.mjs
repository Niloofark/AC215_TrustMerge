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

  setAttribute(name, value) {
    this[name] = value;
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

  const cardFile = new URL("../../src/trustmerge_mcp/widget/company_card.html", import.meta.url);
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
  let finish;
  const reply = new Promise((resolve) => { finish = resolve; });
  const { card, control, show } = await boot({
    tool: async (call) => {
      toolCalls.push(JSON.parse(JSON.stringify(call)));
      return reply;
    },
    send: async (payload) => {
      chatMessages.push(payload.content[0].text);
      return { isError: true };
    },
  });
  show(extract);
  const confirm = control("confirm");
  control("field-name").value = "  \u061C\u2067Air\u200B Canada\u2069  ";
  const inFlight = confirm.onclick();
  await confirm.onclick();
  assert.deepEqual(toolCalls, [{ name: "update_company", arguments: { fields: { name: "Air Canada" } } }]);
  assert.deepEqual(chatMessages, []);
  finish({ structuredContent: { job_id: jobId } });
  await inFlight;
  assert.equal(confirm.disabled, true);
  assert.deepEqual(chatMessages, ["TrustMerge started update " + jobId + ". Check its status."]);
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.match(text(card), new RegExp(jobId));
});

test("a refused Confirm explains what to fix and can be retried", async () => {
  const { card, control, show } = await boot({
    send() { assert.fail("A refused tool call must not send a chat message"); },
    tool: async () => ({
      isError: true,
      content: [{ type: "text", text: "not_a_plain_number: Assets and revenue must be plain numbers." }],
    }),
  });
  show(extract);
  await control("confirm").onclick();
  await control("confirm").onclick();
  assert.equal(control("confirm").disabled, false);
  assert.equal(text(card).match(/Assets and revenue must be plain numbers/g).length, 1);
});

test("a failed Confirm connection keeps both buttons locked until the job is checked", async () => {
  const { card, control, show } = await boot({ tool() { throw new Error("Connection closed"); } });
  show(extract);
  await control("confirm").onclick();
  assert.equal(control("confirm").disabled, true);
  assert.equal(control("cancel").disabled, true);
  assert.match(text(card), /Check the jobs list/);
});

test("Confirm needs a name before starting a job", async () => {
  const { card, control, show } = await boot({ tool() { assert.fail("Must check the name before calling"); } });
  show(extract);
  control("field-name").value = " \u200B\u200C\u200D ";
  await control("confirm").onclick();
  assert.equal(control("confirm").disabled, false);
  assert.match(text(card), /Enter a company name/);
});

test("Confirm keeps joiners that are part of a company's spelling", async () => {
  const name = "شرکت\u200Cنمونه";
  const sentNames = [];
  const tool = async (call) => {
    sentNames.push(call.arguments.fields.name);
    return { structuredContent: { job_id: jobId } };
  };
  const { control, show } = await boot({ tool });
  show(extract);
  control("field-name").value = name;
  await control("confirm").onclick();
  assert.deepEqual(sentNames, [name]);
});

test("the card leaves an unsupported amount blank and keeps the quote", async () => {
  const { card, control, show } = await boot();
  show({ ...extract, fields: [
    ...extract.fields,
    { field: "assets", value: "500", number: null, quote: "Assets were CAD 500." },
  ] });
  assert.equal(control("field-assets").value, "");
  assert.match(text(card), /Assets were CAD 500/);
  assert.match(text(card), /Enter a plain number/);
});

test("Cancel and Approve each show their own copyable message when refused", async () => {
  const { card, control, show } = await boot({ send() { throw new Error("Host refused"); } });
  show(extract);
  await control("cancel").onclick();
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.match(text(card), /Do not update TrustMerge with these values/);

  show(done);
  await control("approve").onclick();
  assert.match(text(card), /Copy and paste it into the chat/);
  assert.match(text(card), /Approved\. Write this TrustMerge record/);
});

test("Approve needs a valid run ID", async () => {
  for (const run_id of [undefined, "bad/run"]) {
    const { card, control, show } = await boot({ send() { assert.fail("Must check the run ID before sending"); } });
    show({ ...done, run_id });
    await control("approve").onclick();
    assert.match(text(card), /The job or run ID is missing/);
  }
});

test("a failed update without details says the job failed", async () => {
  const { card, show } = await boot();
  show({ ...done, state: "failed", error: null, record: null });
  assert.match(text(card), /The update failed/);
});
