import assert from "node:assert/strict";
import test from "node:test";
import * as pulumi from "@pulumi/pulumi";

process.env.PULUMI_CONFIG = JSON.stringify({ "gcp:project": "trustmerge" });

const resources: pulumi.runtime.MockResourceArgs[] = [];
pulumi.runtime.setMocks({
    newResource: (args) => {
        resources.push(args);
        if (args.type === "gcp:redis/instance:Instance") {
            return {
                id: args.name,
                state: {
                    ...args.inputs,
                    authString: "test:/?@#% auth",
                    host: "10.76.0.10",
                    port: 6378,
                    serverCaCerts: [{ cert: "test-ca-one" }, { cert: "test-ca-two" }],
                },
            };
        }
        if (args.type === "gcp:filestore/instance:Instance") {
            return {
                id: args.name,
                state: {
                    ...args.inputs,
                    networks: [{ ipAddresses: ["10.76.0.20"] }],
                },
            };
        }
        if (args.type === "gcp:secretmanager/secretVersion:SecretVersion") {
            return { id: args.name, state: { ...args.inputs, version: "1" } };
        }
        return { id: args.name, state: args.inputs };
    },
    call: (args) => args.inputs,
}, "trustmerge-cloud-run-foundation", "test");

test("rejects a project or location outside the production target", () => {
    const valid = { "gcp:project": "trustmerge" };
    const namespace = "trustmerge-cloud-run-foundation";
    for (const [key, value, message] of [
        ["gcp:project", "other-project", /must use the trustmerge project/],
        [`${namespace}:region`, "us-east1", /must use us-central1/],
        [`${namespace}:zone`, "us-east1-a", /Choose a us-central1 zone/],
    ] as const) {
        pulumi.runtime.setAllConfig({ ...valid, [key]: value });
        assert.throws(() => require("../index.js"), message);
    }
    pulumi.runtime.setAllConfig(valid);
});

test("creates the production private foundation with safe outputs", async () => {
    await pulumi.runtime.runInPulumiStack(async () => {
        const foundation = await import("../index.js");
        const output = await new Promise<readonly unknown[]>((resolve) => {
            pulumi.all([
                foundation.redisAddress,
                foundation.redisPort,
                foundation.nfsAddress,
                foundation.nfsShare,
                foundation.redisUrlSecretName,
                foundation.redisCaSecretName,
                foundation.redisUrlSecretVersion,
                foundation.redisCaSecretVersion,
            ]).apply((values) => {
                resolve(values);
                return values;
            });
        });

        const redis = resources.find((resource) => resource.type === "gcp:redis/instance:Instance");
        assert.deepEqual(redis?.inputs.persistenceConfig, {
            persistenceMode: "RDB",
            rdbSnapshotPeriod: "TWELVE_HOURS",
        });
        assert.equal(redis?.inputs.tier, "STANDARD_HA");
        assert.equal(redis?.inputs.memorySizeGb, 1);
        assert.equal(redis?.inputs.redisVersion, "REDIS_7_2");
        assert.equal(redis?.inputs.authEnabled, true);
        assert.equal(redis?.inputs.transitEncryptionMode, "SERVER_AUTHENTICATION");

        const filestore = resources.find((resource) => resource.type === "gcp:filestore/instance:Instance");
        assert.deepEqual(filestore?.inputs.fileShares, {
            name: "trustmerge",
            capacityGb: 100,
            nfsExportOptions: [{
                ipRanges: ["10.76.0.0/24"],
                accessMode: "READ_WRITE",
                squashMode: "NO_ROOT_SQUASH",
            }],
        });
        assert.deepEqual(filestore?.inputs.performanceConfig, { fixedIops: { maxIops: 2000 } });
        assert.equal(filestore?.inputs.tier, "ZONAL");
        assert.equal(filestore?.inputs.networks[0].network, "trustmerge-production");

        const apiServices = resources.filter((resource) => resource.type === "gcp:projects/service:Service");
        assert.deepEqual(apiServices.map((resource) => resource.inputs.service).sort(), [
            "aiplatform.googleapis.com",
            "compute.googleapis.com",
            "file.googleapis.com",
            "redis.googleapis.com",
            "run.googleapis.com",
            "secretmanager.googleapis.com",
        ]);
        for (const service of apiServices) {
            assert.equal(service.inputs.disableOnDestroy, false);
        }

        const redisUrlVersion = resources.find((resource) => resource.name === "trustmerge-production-redis-url"
            && resource.type === "gcp:secretmanager/secretVersion:SecretVersion");
        const redisCaVersion = resources.find((resource) => resource.name === "trustmerge-production-redis-ca"
            && resource.type === "gcp:secretmanager/secretVersion:SecretVersion");
        assert.equal(redisUrlVersion?.inputs.deletionPolicy, "ABANDON");
        assert.equal(redisCaVersion?.inputs.deletionPolicy, "ABANDON");
        const redisUrl = secretMockValue(await resolveOutput(redisUrlVersion?.inputs.secretData));
        const redisCaBundle = secretMockValue(await resolveOutput(redisCaVersion?.inputs.secretData));
        assert.equal(redisUrl, "rediss://default:test%3A%2F%3F%40%23%25%20auth@10.76.0.10:6378/0?ssl_ca_certs=%2Fsecrets%2Fredis-ca%2Fca.pem");
        assert.equal(redisCaBundle, "test-ca-one\ntest-ca-two");

        assert.deepEqual(output, [
            "10.76.0.10",
            6378,
            "10.76.0.20",
            "trustmerge",
            "trustmerge-production-redis-url",
            "trustmerge-production-redis-ca",
            "1",
            "1",
        ]);

    });
});

function resolveOutput(value: pulumi.Input<string> | undefined): Promise<unknown> {
    return new Promise((resolve) => {
        pulumi.output(value).apply((resolved) => {
            resolve(resolved);
            return resolved;
        });
    });
}

function secretMockValue(value: unknown): string {
    assert.equal(typeof value, "object");
    assert.notEqual(value, null);
    assert.ok("value" in (value as object));
    const secretEnvelope = value as { value: unknown };
    assert.equal(typeof secretEnvelope.value, "string");
    return secretEnvelope.value as string;
}
