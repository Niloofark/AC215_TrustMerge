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
                    authString: "test-auth",
                    host: "10.76.0.10",
                    port: 6378,
                    serverCaCerts: [{ cert: "test-ca" }],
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
        return { id: args.name, state: args.inputs };
    },
    call: (args) => args.inputs,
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
        assert.equal(redis?.inputs.authEnabled, true);
        assert.equal(redis?.inputs.transitEncryptionMode, "SERVER_AUTHENTICATION");

        const filestore = resources.find((resource) => resource.type === "gcp:filestore/instance:Instance");
        assert.deepEqual(filestore?.inputs.fileShares, { name: "trustmerge", capacityGb: 100 });
        assert.deepEqual(filestore?.inputs.performanceConfig, { fixedIops: { maxIops: 2000 } });
        assert.equal(filestore?.inputs.tier, "ZONAL");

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

        assert.deepEqual(output, [
            "10.76.0.10",
            6378,
            "10.76.0.20",
            "trustmerge",
            "trustmerge-production-redis-url",
            "trustmerge-production-redis-ca",
        ]);

    });
});
