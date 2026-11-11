// tsconfig.json limits the global types to vite/client (the app runs in a browser); this file, which reads files
// when the tests run, needs Node's.
/// <reference types="node" />
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { errorMessage } from "./api/client";

// The image renders nginx.conf.template when the container starts, and nginx refuses to start on a mistake in the
// result (a misspelt placeholder is an unknown variable). These tests cannot run nginx: they read the template and the
// Dockerfile, as files next to this folder, and check what the deployed app relies on: the placeholders, the
// variables the image sets, the headers (the API key among them) and the certificate check of /api/, its rate limits
// and its 429 answer. The real validation is `nginx -t`, which `scripts/check.sh frontend` runs in the built runtime
// image (it renders the template with the image's start-up script first), and CI runs that script.
const read = (name: string): string => readFileSync(new URL(`../${name}`, import.meta.url), "utf8");

const template = read("nginx.conf.template");
const dockerfile = read("Dockerfile");

// Without the comments, so a directive that is only commented out does not count.
function withoutComments(text: string): string {
  return text.replace(/^\s*#.*$/gm, "");
}

// The text between the braces of `<header> { ... }`. The braces of the ${...} placeholders balance, so counting works.
function blockOf(text: string, header: string): string {
  const start = text.indexOf(header);
  if (start < 0) throw new Error(`no "${header}" in the text`);
  const open = text.indexOf("{", start);
  let depth = 0;
  for (let i = open; i < text.length; i++) {
    if (text[i] === "{") depth++;
    if (text[i] === "}" && --depth === 0) return text.slice(open + 1, i);
  }
  throw new Error(`"${header}" is never closed`);
}

// The instructions of the last stage (the one a plain `docker build` and Compose build), without comments and with
// continued lines joined.
function runtimeStage(text: string): string {
  const stages = text.split(/^(?=FROM\s)/m);
  const stage = stages.find((s) => /^FROM\s.*\sAS\s+runtime\s*$/m.test(s.split("\n")[0]));
  if (!stage) throw new Error("the Dockerfile has no runtime stage");
  if (stage !== stages[stages.length - 1]) throw new Error("the runtime stage is not the last one");
  return withoutComments(stage).replace(/\\\r?\n/g, " ");
}

describe("nginx.conf.template", () => {
  it("has only the placeholders the image's start-up script fills in", () => {
    const names = [...template.matchAll(/\$\{([A-Z][A-Z0-9_]*)\}/g)].map((match) => match[1]);
    expect([...new Set(names)].sort()).toEqual(["API_KEY", "API_UPSTREAM", "NGINX_LOCAL_RESOLVERS"]);
  });

  it("adds the API key on the server, so the browser never holds it", () => {
    const api = withoutComments(blockOf(template, "location /api/"));
    expect(api).toMatch(/^\s*proxy_set_header\s+X-API-Key\s+"\$\{API_KEY\}";/m);
  });

  it("never passes a caller's credentials on to the API and checks the API's certificate", () => {
    const api = withoutComments(blockOf(template, "location /api/"));
    expect(api).toMatch(/^\s*proxy_set_header\s+Authorization\s+"";/m);
    expect(api).toMatch(/^\s*proxy_set_header\s+X-Serverless-Authorization\s+"";/m);
    expect(api).toMatch(/^\s*proxy_ssl_verify\s+on;/m);
  });
});

describe("the rate limits of /api/", () => {
  // Zones and maps belong to the http context, where the image includes this file: above the server block.
  const topLevel = withoutComments(template.slice(0, template.search(/^server\s*\{/m)));
  const api = withoutComments(blockOf(template, "location /api/"));

  it("count the app instance's requests, and its writes apart, in zones declared outside the server", () => {
    expect(topLevel).toMatch(/^\s*limit_req_zone\s+\$server_name\s+zone=tm_api:1m\s+rate=30r\/s;/m);
    expect(topLevel).toMatch(/^\s*limit_req_zone\s+\$tm_write_key\s+zone=tm_writes:1m\s+rate=2r\/s;/m);
  });

  it("key the writes' zone on a map that is empty for reads, which nginx does not count", () => {
    const map = blockOf(topLevel, "map $request_method $tm_write_key");
    for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
      expect(map).toMatch(new RegExp(`^\\s*${method}\\s+\\$server_name;`, "m"));
    }
    expect(map).toMatch(/^\s*default\s+"";/m);
  });

  it("apply to /api/ with a burst, and answer 429", () => {
    // 300, not 60: a slider drag without the page's debounce sends 100 requests in a second, and a page load a few more.
    expect(api).toMatch(/^\s*limit_req\s+zone=tm_api\s+burst=300\s+nodelay;/m);
    expect(api).toMatch(/^\s*limit_req\s+zone=tm_writes\s+burst=20\s+nodelay;/m);
    expect(api).toMatch(/^\s*limit_req_status\s+429;/m);
  });

  it("answer 429 with a JSON body that the app's error message shows", () => {
    expect(api).toMatch(/^\s*error_page\s+429\s*=\s*@tm_429;/m);
    const named = withoutComments(blockOf(template, "location @tm_429"));
    expect(named).toMatch(/^\s*default_type\s+application\/json;/m);
    const body = /^\s*return\s+429\s+'(.*)';/m.exec(named)?.[1];
    expect(body).toBeDefined();
    const reply: unknown = JSON.parse(body ?? "");
    expect(errorMessage(429, reply)).toBe("Too many requests; try again in a moment.");
  });
});

describe("what /api/ passes on to the API", () => {
  const api = withoutComments(blockOf(template, "location /api/"));

  it("streams request bodies, so an upload is not held in the instance's memory first", () => {
    expect(api).toMatch(/^\s*proxy_request_buffering\s+off;/m);
  });

  it("turns a redirect's absolute Location into a path, since proxy_redirect default does not with a variable upstream", () => {
    const rule = /^\s*proxy_redirect\s+~(\S+)\s+(\S+);/m.exec(api);
    expect(rule).not.toBeNull();
    const [, pattern, replacement] = rule ?? [];
    expect(replacement).toBe("$1");
    const location = "https://trustmerge-api-587577989771.us-central1.run.app/api/runs/";
    expect(location.replace(new RegExp(pattern), "$1")).toBe("/api/runs/");
    expect("/api/runs/".replace(new RegExp(pattern), "$1")).toBe("/api/runs/");
  });

  it("sends that path as it is, since nginx would otherwise make it absolute with its own scheme and port", () => {
    // By default (absolute_redirect on) nginx turns a Location that starts with "/" into http://<Host>/..., which is
    // not the browser's https URL behind Cloud Run.
    expect(api).toMatch(/^\s*absolute_redirect\s+off;/m);
  });
});

describe("the frontend Dockerfile's runtime stage", () => {
  const stage = runtimeStage(dockerfile);

  it("sets the upstream and asks the start-up script for the resolvers", () => {
    expect(stage).toMatch(/^ENV\b.*\bAPI_UPSTREAM=\S+/m);
    expect(stage).toMatch(/^ENV\b.*\bNGINX_ENTRYPOINT_LOCAL_RESOLVERS=1(\s|$)/m);
  });

  it("lets the start-up script substitute only the template's placeholders", () => {
    // Without a filter it replaces every variable of the environment that the template spells like a $name, which is
    // how a key with a dollar sign (or an nginx variable named like an environment variable) breaks the file.
    const filter = /^ENV\b.*\bNGINX_ENVSUBST_FILTER='([^']+)'(\s|$)/m.exec(stage)?.[1];
    expect(filter).toBeDefined();
    const pattern = new RegExp(filter ?? "");
    const names = [...template.matchAll(/\$\{([A-Z][A-Z0-9_]*)\}/g)].map((match) => match[1]);
    for (const name of names) expect(name).toMatch(pattern);
    // The resolvers' name is not an ENV of the Dockerfile: the image's 15-local-resolvers.envsh exports it.
    expect("NGINX_LOCAL_RESOLVERS").toMatch(pattern);
    for (const other of ["HOME", "PATH", "API_KEY_OLD", "MY_API_KEY", "NGINX_ENTRYPOINT_LOCAL_RESOLVERS"]) {
      expect(other).not.toMatch(pattern);
    }
  });

  it("sets an empty API key by default, so the start-up script always replaces the placeholder", () => {
    // An unset name is left as ${API_KEY}, which nginx rejects. Empty means no key, as under Docker Compose.
    expect(stage).toMatch(/^ENV\b.*\bAPI_KEY=""(\s|$)/m);
  });

  it("copies the template where the start-up script looks for it", () => {
    expect(stage).toMatch(
      /^COPY\s+(--\S+\s+)*nginx\.conf\.template\s+\/etc\/nginx\/templates\/default\.conf\.template\s*$/m,
    );
  });
});
