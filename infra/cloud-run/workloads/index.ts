import * as gcp from "@pulumi/gcp";
import * as pulumi from "@pulumi/pulumi";
import { verifiedMcpUrl } from "./mcp-url";

const config = new pulumi.Config();
const project = "trustmerge";
const region = "us-central1";
const registry = `${region}-docker.pkg.dev/${project}/trustmerge`;
const mcpName = "trustmerge-mcp";
// The course project's numeric ID is part of its deterministic Cloud Run hostname.
const mcpHost = `${mcpName}-587577989771.${region}.run.app`;
const foundation = new pulumi.StackReference(config.require("foundationStack"));
const output = (name: string) => foundation.requireOutput(name).apply((value) => {
    if (typeof value !== "string" || !value) throw new Error(`Missing foundation output ${name}`);
    return value;
});

const network = output("networkName");
const subnetwork = output("subnetName");
const vpcAccess = {
    egress: "PRIVATE_RANGES_ONLY",
    networkInterfaces: [{ network, subnetwork }],
};
const nfs = {
    name: "shared-data",
    nfs: { server: output("nfsAddress"), path: output("nfsShare").apply((name) => `/${name}`) },
};
const dataMount = { name: nfs.name, mountPath: "/data" };

function serviceAccount(name: string) {
    return new gcp.serviceaccount.Account(name, { project, accountId: name });
}

function imageFor(part: string, key = `${part}Image`): string {
    const image = config.require(key);
    const prefix = `${registry}/${part}@sha256:`;
    if (!image.startsWith(prefix) || !/^[0-9a-f]{64}$/.test(image.slice(prefix.length))) {
        throw new Error(`Set ${key} to the published Artifact Registry image digest.`);
    }
    return image;
}

const seedAccount = serviceAccount("tm-production-seed");
const seedImage = imageFor("seed");
const seed = new gcp.cloudrunv2.Job("seed-benchmark", {
    name: "trustmerge-seed-benchmark", project, location: region,
    template: {
        taskCount: 1,
        parallelism: 1,
        template: {
            serviceAccount: seedAccount.email,
            vpcAccess,
            maxRetries: 0,
            timeout: "600s",
            volumes: [nfs],
            containers: [{
                image: seedImage,
                volumeMounts: [dataMount],
                envs: [{ name: "TM_SEED_IMAGE", value: seedImage }],
            }],
        },
    },
});

// Populate a version directly in Secret Manager before selecting it for the worker.
const jevSecret = new gcp.secretmanager.Secret("jev-key", {
    project, secretId: "trustmerge-production-jev-key", replication: { auto: {} },
}, { protect: true });
const jevVersion = config.get("jevKeyVersion");
if (jevVersion !== undefined && !/^[1-9][0-9]*$/.test(jevVersion)) {
    throw new Error("Set jevKeyVersion to a numeric Secret Manager version.");
}

const enableRuntime = config.getBoolean("enableRuntime") ?? false;
let api: gcp.cloudrunv2.Service | undefined;
let mcp: gcp.cloudrunv2.Service | undefined;

if (enableRuntime) {
    const workerSeedImage = imageFor("seed", "workerSeedImage");
    const benchmarkRoot = `/data/benchmarks/${workerSeedImage.split("@sha256:")[1]}`;
    const members = config.requireObject<string[]>("mcpInvokers");
    if (!Array.isArray(members) || !members.length
        || members.some((member) => typeof member !== "string" || !/^(user|group|serviceAccount):[^\s]+$/.test(member))) {
        throw new Error("Set mcpInvokers to the users, groups, or service accounts that may call MCP.");
    }

    const apiAccount = serviceAccount("tm-production-api");
    const workerAccount = serviceAccount("tm-production-worker");
    const mcpAccount = serviceAccount("tm-production-mcp");

    const vertex = new gcp.projects.IAMMember("vertex-extraction", {
        project, role: "roles/aiplatform.user", member: pulumi.interpolate`serviceAccount:${apiAccount.email}`,
    });
    const urlSecret = output("redisUrlSecretName");
    const urlVersion = output("redisUrlSecretVersion");
    const caSecret = output("redisCaSecretName");
    const caVersion = output("redisCaSecretVersion");
    const secretAccess = [apiAccount, workerAccount].flatMap((account, index) => (
        [urlSecret, caSecret].map((secretId, item) => new gcp.secretmanager.SecretIamMember(`redis-${index}-${item}`, {
            project, secretId, role: "roles/secretmanager.secretAccessor",
            member: pulumi.interpolate`serviceAccount:${account.email}`,
        }))
    ));

    const jevAccess = jevVersion ? [new gcp.secretmanager.SecretIamMember("worker-jev-key", {
        project, secretId: jevSecret.secretId, role: "roles/secretmanager.secretAccessor",
        member: pulumi.interpolate`serviceAccount:${workerAccount.email}`,
    })] : [];

    const redisEnv = { name: "TM_REDIS_URL", valueSource: { secretKeyRef: { secret: urlSecret, version: urlVersion } } };
    const redisCa = {
        name: "redis-ca",
        secret: { secret: caSecret, items: [{ path: "ca.pem", version: caVersion }] },
    };
    const caMount = { name: redisCa.name, mountPath: "/secrets/redis-ca" };
    const sharedEnv = [
        { name: "TM_JOBS_DIR", value: "/data/jobs" },
        { name: "TM_RUNS_DIR", value: "/data/runs" },
        { name: "TM_APP_RUNS_DIR", value: "/data/app_runs" },
        redisEnv,
    ];

    api = new gcp.cloudrunv2.Service("jobs-api", {
        name: "trustmerge-jobs-api", project, location: region, deletionProtection: true,
        invokerIamDisabled: false,
        template: {
            serviceAccount: apiAccount.email,
            vpcAccess,
            executionEnvironment: "EXECUTION_ENVIRONMENT_GEN2",
            scaling: { minInstanceCount: 0, maxInstanceCount: 1 },
            volumes: [nfs, redisCa],
            containers: [{
                image: imageFor("api"),
                ports: { containerPort: 9000 },
                resources: { limits: { cpu: "1", memory: "1Gi" } },
                volumeMounts: [dataMount, caMount],
                envs: [
                    ...sharedEnv,
                    { name: "TM_JOBS_ENABLED", value: "true" },
                    { name: "TM_EXTRACT_ENABLED", value: "true" },
                    { name: "TM_EXTRACT_AUTH", value: "adc" },
                    { name: "TM_EXTRACT_PROJECT", value: project },
                    { name: "TM_REVIEWS_DIR", value: "/data/reviews" },
                ],
            }],
        },
    }, { dependsOn: [vertex, ...secretAccess] });

    new gcp.cloudrunv2.WorkerPool("job-worker", {
        name: "trustmerge-worker", project, location: region, deletionProtection: true,
        scaling: { manualInstanceCount: 1 },
        template: {
            serviceAccount: workerAccount.email,
            vpcAccess,
            volumes: [nfs, redisCa],
            containers: [{
                image: imageFor("worker"),
                args: ["bash", "-ec", [
                    'if [[ ! -r "$TM_BENCHMARK_ROOT/.trustmerge-benchmark-image" ]]',
                    '  || [[ "$(cat "$TM_BENCHMARK_ROOT/.trustmerge-benchmark-image")" != "$TM_SEED_IMAGE" ]]; then',
                    '  echo "Run the benchmark seed job for this image before starting the worker." >&2',
                    "  exit 1",
                    "fi",
                    "exec tm-worker",
                ].join("\n")],
                resources: { limits: { cpu: "4", memory: "10Gi" } },
                volumeMounts: [dataMount, caMount],
                envs: [
                    ...sharedEnv,
                    { name: "TM_JEV_ENABLED", value: jevVersion ? "true" : "false" },
                    ...(jevVersion ? [{ name: "OPENROUTER_API_KEY", valueSource: {
                        secretKeyRef: { secret: jevSecret.secretId, version: jevVersion },
                    } }] : []),
                    { name: "TM_SEED_IMAGE", value: workerSeedImage },
                    { name: "TM_BENCHMARK_ROOT", value: benchmarkRoot },
                    { name: "TM_BENCH", value: `${benchmarkRoot}/raw/madi` },
                    { name: "TM_BASELINE_MAPPING", value: `${benchmarkRoot}/normalized/schema_mapping.csv` },
                ],
            }],
        },
    }, { dependsOn: [...secretAccess, ...jevAccess] });

    const apiAccess = new gcp.cloudrunv2.ServiceIamBinding("api-invokers", {
        project, location: region, name: api.name, role: "roles/run.invoker",
        members: [pulumi.interpolate`serviceAccount:${mcpAccount.email}`],
    });
    mcp = new gcp.cloudrunv2.Service("mcp", {
        name: mcpName, project, location: region, deletionProtection: true,
        invokerIamDisabled: false,
        template: {
            serviceAccount: mcpAccount.email,
            scaling: { minInstanceCount: 0, maxInstanceCount: 1 },
            containers: [{
                image: imageFor("mcp"), args: ["--transport", "streamable-http", "--host", "0.0.0.0"],
                ports: { containerPort: 8080 },
                resources: { limits: { cpu: "1", memory: "512Mi" } },
                envs: [
                    { name: "TM_API_URL", value: api.uri },
                    { name: "TM_API_CLOUD_RUN_AUDIENCE", value: api.uri },
                    { name: "TM_APP_URL", value: config.get("reviewAppUrl") ?? "" },
                    { name: "TM_MCP_ALLOWED_HOSTS", value: mcpHost },
                ],
            }],
        },
    }, { dependsOn: apiAccess });

    new gcp.cloudrunv2.ServiceIamBinding("mcp-invokers", {
        project, location: region, name: mcp.name, role: "roles/run.invoker", members: [...new Set(members)],
    });
}

export const seedJob = seed.name;
export const apiUrl = api?.uri;
export const mcpUrl = mcp?.urls.apply((urls) => verifiedMcpUrl(urls, mcpHost));
