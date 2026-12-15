import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import test from "node:test";
import { currentContext, requireClusterContext } from "../kubeContext";
import { readSettings } from "../settings";
import { source, valid } from "./fixture";

test("reads the config with plain email principals", () => {
    const settings = readSettings(source(valid));
    assert.equal(settings.publicAccess, true);
    assert.deepEqual(settings.mcpPrincipals, ["ana@example.com", "bo@example.org"]);
    assert.equal(readSettings(source({ ...valid, publicAccess: "false" })).publicAccess, false);
    assert.equal(readSettings(source({ ...valid, jevSecretVersion: "" })).jevSecretVersion, "");
});

test("publicAccess defaults to closed", () => {
    const { publicAccess: _, ...unset } = valid;
    assert.equal(readSettings(source(unset)).publicAccess, false);
});

test("demoEndsAt needs a timezone and may already be past", () => {
    for (const demoEndsAt of ["2027-01-31T18:59:59-05:00", "2027-01-31T23:59:59.5Z", "2020-01-01T00:00:00Z"]) {
        assert.equal(readSettings(source({ ...valid, demoEndsAt })).demoEndsAt, demoEndsAt);
    }
    for (const demoEndsAt of ["2027-01-31", "2027-01-31T23:59:59", "soon+01:00"]) {
        assert.throws(() => readSettings(source({ ...valid, demoEndsAt })), /demoEndsAt must be an ISO time/, demoEndsAt);
    }
});

test("rejects bad digests and values", () => {
    for (const key of ["apiDigest", "frontendDigest", "mcpDigest", "workerDigest"]) {
        assert.throws(() => readSettings(source({ ...valid, [key]: "A".repeat(64) })), new RegExp(key));
        assert.throws(() => readSettings(source({ ...valid, [key]: "a".repeat(63) })), new RegExp(key));
        assert.throws(() => readSettings(source({ ...valid, [key]: `sha256:${"a".repeat(64)}` })), new RegExp(key));
        const { [key]: _, ...missing } = valid;
        assert.throws(() => readSettings(source(missing)), new RegExp(key));
    }
    for (const [key, value] of [
        ["clusterName", "other"],
        ["clusterLocation", "us-east1-b"],
        ["jevSecretVersion", "latest"],
        ["demoEndsAt", "2027-01-31T23:59:59"],
        ["publicAccess", "yes"],
        ["mcpPrincipals", ""],
        ["mcpPrincipals", "user:ana@example.com"],
        ["mcpPrincipals", " , "],
    ]) {
        assert.throws(() => readSettings(source({ ...valid, [key]: value })), Error, `${key}=${value}`);
    }
});

test("rejects an empty demoEndsAt", () => {
    for (const demoEndsAt of ["", "   "]) {
        assert.throws(() => readSettings(source({ ...valid, demoEndsAt })), /Set the demoEndsAt config value/);
    }
});

test("accepts the sslip.io hostname but rejects URLs and malformed hostname labels", () => {
    assert.equal(readSettings(source(valid)).domain, "34-1-2-3.sslip.io");
    for (const domain of [
        "",
        "34.1.2.3",
        "https://34-1-2-3.sslip.io",
        "34-1-2-3.sslip.io/jobs/new",
        "34-1-2-3.sslip.io.",
        "34-1-2-3.sslip.io:8080",
        "34-1-2-3..sslip.io",
        "34-1-2-3.sslip_.io",
        "-34-1-2-3.sslip.io",
        "34-1-2-3.sslip.io ",
        `${"a".repeat(64)}.sslip.io`,
        [...Array(4).fill("a".repeat(61)), "io"].join("."),
    ]) {
        assert.throws(() => readSettings(source({ ...valid, domain })), /domain must be a plain hostname/, domain);
    }
});

test("requires the gcloud context of cluster trustmerge", () => {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tm-kube-"));
    const write = (name: string, context: string) => {
        const file = path.join(dir, name);
        fs.writeFileSync(file, `apiVersion: v1\nkind: Config\ncurrent-context: ${context}\ncontexts: []\n`);
        return file;
    };
    const good = write("good", "gke_trustmerge_us-central1-a_trustmerge");
    const other = write("other", "gke_trustmerge_us-central1-a_other");
    try {
        assert.equal(currentContext({ KUBECONFIG: good }), "gke_trustmerge_us-central1-a_trustmerge");
        assert.equal(requireClusterContext("trustmerge", "us-central1-a", "trustmerge", { KUBECONFIG: good }),
            "gke_trustmerge_us-central1-a_trustmerge");
        assert.throws(() => requireClusterContext("trustmerge", "us-central1-a", "trustmerge", { KUBECONFIG: other }), /not gke_trustmerge/);
        assert.throws(() => requireClusterContext("trustmerge", "us-central1-a", "trustmerge", { KUBECONFIG: path.join(dir, "missing") }), /unset/);
        // kubectl takes the first file that sets current-context.
        assert.equal(currentContext({ KUBECONFIG: [path.join(dir, "missing"), other, good].join(path.delimiter) }),
            "gke_trustmerge_us-central1-a_other");
    } finally {
        fs.rmSync(dir, { recursive: true, force: true });
    }
});
