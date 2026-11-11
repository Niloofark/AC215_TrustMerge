// tsconfig.json limits the global types to vite/client (the app runs in a browser); this file, which reads files
// when the tests run, needs Node's.
/// <reference types="node" />
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// The image renders nginx.conf.template when the container starts, and nginx refuses to start on a mistake in the
// result (a misspelt placeholder is an unknown variable). CI cannot run `nginx -t` in the built image, so these
// tests read the template and the Dockerfile, as files next to this folder, and check what the deployed app
// relies on: the placeholders, the variables the image sets, the headers (the API key among them) and the
// certificate check of /api/, and its rate limits.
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
    expect(api).toMatch(/^\s*limit_req\s+zone=tm_api\s+burst=60\s+nodelay;/m);
    expect(api).toMatch(/^\s*limit_req\s+zone=tm_writes\s+burst=20\s+nodelay;/m);
    expect(api).toMatch(/^\s*limit_req_status\s+429;/m);
  });
});

describe("the frontend Dockerfile's runtime stage", () => {
  const stage = runtimeStage(dockerfile);

  it("sets the upstream and asks the start-up script for the resolvers", () => {
    expect(stage).toMatch(/^ENV\b.*\bAPI_UPSTREAM=\S+/m);
    expect(stage).toMatch(/^ENV\b.*\bNGINX_ENTRYPOINT_LOCAL_RESOLVERS=1(\s|$)/m);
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
