const assert = require("node:assert/strict");
const pulumi = require("@pulumi/pulumi");
const { verifiedMcpUrl } = require("./node_modules/.cloud-run-test/mcp-url.js");

const project = "trustmerge-cloud-run-workloads";
const registered = new Map();
const foundation = {
    networkName: "test-network",
    subnetName: "test-subnet",
    nfsAddress: "10.1.2.3",
    nfsShare: "shared",
    redisUrlSecretName: "test-redis-url",
    redisUrlSecretVersion: "2",
    redisCaSecretName: "test-redis-ca",
    redisCaSecretVersion: "3",
};
pulumi.runtime.setMocks({
    newResource(resource) {
        const state = { ...resource.inputs };
        if (resource.type === "pulumi:pulumi:StackReference") {
            state.outputs = foundation;
            state.secretOutputNames = [];
        }
        if (resource.type === "gcp:serviceaccount/account:Account") {
            state.email = resource.name + "@trustmerge.iam.gserviceaccount.com";
        }
        if (resource.type === "gcp:cloudrunv2/service:Service") {
            state.uri = "https://" + resource.name + ".run.app";
            state.urls = [state.uri, "https://trustmerge-mcp-587577989771.us-central1.run.app"];
        }
        registered.set(resource.name, resource);
        return { id: resource.name, state };
    },
    call(args) { return args.inputs; },
}, project, "test", false);

const config = {
    foundationStack: "organization/foundation/production",
    ...Object.fromEntries(["seed", "api", "worker", "mcp"].map((part) => [
        part + "Image", `us-central1-docker.pkg.dev/trustmerge/trustmerge/${part}@sha256:${"a".repeat(64)}`,
    ])),
    enableRuntime: "true",
    ...(process.argv.includes("--jev") ? { jevKeyVersion: "7" } : {}),
    workerSeedImage: `us-central1-docker.pkg.dev/trustmerge/trustmerge/seed@sha256:${"b".repeat(64)}`,
    mcpInvokers: '["group:test@example.edu"]',
};
pulumi.runtime.setAllConfig(Object.fromEntries(
    Object.entries(config).map(([key, value]) => [project + ":" + key, value]),
));

async function main() {
    const outputs = await pulumi.runtime.runInPulumiStack(() => require("./node_modules/.cloud-run-test/index.js"));
    await Promise.all(Object.values(outputs).map((value) => pulumi.output(value).promise()));
    await pulumi.runtime.waitForRPCs();

    const api = registered.get("jobs-api").inputs;
    const mcp = registered.get("mcp").inputs;
    const worker = registered.get("job-worker").inputs;
    const seed = registered.get("seed-benchmark").inputs;
    assert.equal(api.invokerIamDisabled, false);
    assert.equal(mcp.invokerIamDisabled, false);
    assert.equal(worker.scaling.manualInstanceCount, 1);
    for (const template of [api.template, worker.template, seed.template.template]) {
        assert.equal(template.volumes[0].nfs.server, foundation.nfsAddress);
        assert.equal(template.containers[0].volumeMounts[0].mountPath, "/data");
    }
    const redis = worker.template.containers[0].envs.find((env) => env.name === "TM_REDIS_URL");
    assert.deepEqual(redis.valueSource.secretKeyRef, { secret: foundation.redisUrlSecretName, version: "2" });
    const audience = mcp.template.containers[0].envs.find((env) => env.name === "TM_API_CLOUD_RUN_AUDIENCE");
    assert.equal(audience.value, "https://jobs-api.run.app");
    const allowedHost = mcp.template.containers[0].envs.find((env) => env.name === "TM_MCP_ALLOWED_HOSTS");
    assert.equal(new URL(outputs.mcpUrl).host, allowedHost.value);
    assert.throws(
        () => verifiedMcpUrl(["https://other.run.app"], allowedHost.value),
        /Cloud Run did not publish the configured MCP hostname/,
    );
    const benchmark = "/data/benchmarks/" + "b".repeat(64);
    const workerEnv = Object.fromEntries(worker.template.containers[0].envs.map((env) => [env.name, env.value]));
    const enabled = process.argv.includes("--jev");
    assert.equal(workerEnv.TM_JEV_ENABLED, String(enabled));
    const key = worker.template.containers[0].envs.find((env) => env.name === "OPENROUTER_API_KEY");
    if (enabled) {
        assert.deepEqual(key.valueSource.secretKeyRef, { secret: "trustmerge-production-jev-key", version: "7" });
        assert.equal(registered.get("worker-jev-key").inputs.member,
            "serviceAccount:tm-production-worker@trustmerge.iam.gserviceaccount.com");
    } else {
        assert.equal(key, undefined);
        assert.equal(registered.has("worker-jev-key"), false);
    }
    for (const service of [api, mcp]) {
        assert.equal(service.template.containers[0].envs.some((env) => env.name === "OPENROUTER_API_KEY"), false);
    }
    assert.equal(workerEnv.TM_BENCHMARK_ROOT, benchmark);
    assert.equal(workerEnv.TM_BENCH, benchmark + "/raw/madi");
    assert.equal(workerEnv.TM_BASELINE_MAPPING, benchmark + "/normalized/schema_mapping.csv");
    assert.deepEqual(registered.get("api-invokers").inputs.members, [
        "serviceAccount:tm-production-mcp@trustmerge.iam.gserviceaccount.com",
    ]);
    assert.deepEqual(registered.get("mcp-invokers").inputs.members, ["group:test@example.edu"]);
    console.log("Cloud Run resource wiring passed with a mocked foundation stack.");
}
main().catch((error) => {
    console.error(error);
    process.exitCode = 1;
});
