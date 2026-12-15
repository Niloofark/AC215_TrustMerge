import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import * as k8s from "@pulumi/kubernetes";
import * as pulumi from "@pulumi/pulumi";
import { createApps, providerArgs } from "../apps";
import { readSettings } from "../settings";
import { source, valid } from "./fixture";

const resources: pulumi.runtime.MockResourceArgs[] = [];
pulumi.runtime.setMocks({
    newResource: (args) => {
        resources.push(args);
        return { id: args.name, state: args.inputs };
    },
    call: (args) => args.inputs,
}, "trustmerge-gke-apps", "test");

const registry = "us-central1-docker.pkg.dev/trustmerge/trustmerge";

// Runs createApps with the given config and returns the mocked resources and outputs.
async function build(overrides: Record<string, string> = {}) {
    resources.length = 0;
    let outputs: ReturnType<typeof createApps> | undefined;
    await pulumi.runtime.runInPulumiStack(async () => {
        const provider = new k8s.Provider("gke", providerArgs("gke_trustmerge_us-central1-a_trustmerge"));
        outputs = createApps(readSettings(source({ ...valid, ...overrides })), provider);
    });
    await new Promise((resolve) => setImmediate(resolve));
    const find = (type: string, name: string) => {
        const found = resources.find((r) => r.type === type && r.name === name);
        assert.ok(found, `${type} ${name}`);
        return found.inputs;
    };
    return { find, outputs: outputs!, all: [...resources] };
}

const deploymentType = "kubernetes:apps/v1:Deployment";
const serviceType = "kubernetes:core/v1:Service";
const backendType = "kubernetes:cloud.google.com/v1:BackendConfig";

function env(container: { env: { name: string; value?: string; valueFrom?: unknown }[] }) {
    return Object.fromEntries(container.env.map((e) => [e.name, e.value ?? e.valueFrom]));
}

const apiKey = { secretKeyRef: { name: "api-key", key: "value" } };

test("every logical name equals its Kubernetes name in namespace trustmerge", async () => {
    const { all } = await build();
    for (const r of all.filter((r) => r.type.startsWith("kubernetes:"))) {
        assert.equal(r.inputs.metadata.name, r.name, r.type);
        assert.equal(r.inputs.metadata.namespace, "trustmerge", r.type);
    }
    const kinds = [...new Set(all.map((r) => r.type).filter((t) => t !== "pulumi:pulumi:Stack"))].sort();
    assert.deepEqual(kinds, [
        "kubernetes:apps/v1:Deployment",
        "kubernetes:cloud.google.com/v1:BackendConfig",
        "kubernetes:core/v1:ConfigMap",
        "kubernetes:core/v1:Service",
        "kubernetes:networking.gke.io/v1:ManagedCertificate",
        "kubernetes:networking.gke.io/v1beta1:FrontendConfig",
        "kubernetes:networking.k8s.io/v1:Ingress",
        "kubernetes:networking.k8s.io/v1:NetworkPolicy",
        "kubernetes:policy/v1:PodDisruptionBudget",
        "pulumi:providers:kubernetes",
    ]);
    const deployments = all.filter((r) => r.type === deploymentType).map((r) => r.name).sort();
    assert.deepEqual(deployments, ["jobs-web", "mcp", "review-api", "review-app"]);
});

test("the provider pins the context and updates ConfigMaps in place", async () => {
    const { all } = await build();
    const provider = all.find((r) => r.type === "pulumi:providers:kubernetes");
    assert.equal(provider?.inputs.context, "gke_trustmerge_us-central1-a_trustmerge");
    assert.equal(provider?.inputs.kubeconfig, "");
    assert.equal(String(provider?.inputs.enableConfigMapMutable), "true");
});

test("review-api reads runs through GCS FUSE with the API key", async () => {
    const { find } = await build();
    const deployment = find(deploymentType, "review-api");
    assert.equal(deployment.spec.replicas, 1);
    assert.deepEqual(deployment.spec.strategy.rollingUpdate, { maxUnavailable: 0, maxSurge: 1 });
    const pod = deployment.spec.template;
    assert.deepEqual(pod.metadata.annotations, {
        "gke-gcsfuse/volumes": "true",
        "gke-gcsfuse/cpu-request": "50m",
        "gke-gcsfuse/memory-request": "64Mi",
        "gke-gcsfuse/ephemeral-storage-request": "256Mi",
    });
    assert.deepEqual(pod.metadata.labels, { "app.kubernetes.io/name": "review-api" });
    assert.equal(pod.spec.serviceAccountName, "review-api");
    assert.deepEqual(pod.spec.nodeSelector, { "trustmerge.dev/pool": "general" });
    assert.deepEqual(pod.spec.volumes, [{
        name: "runs",
        csi: {
            driver: "gcsfuse.csi.storage.gke.io",
            readOnly: true,
            volumeAttributes: { bucketName: "trustmerge-data", mountOptions: "implicit-dirs" },
        },
    }]);
    const [api] = pod.spec.containers;
    assert.equal(api.image, `${registry}/api@sha256:${"a".repeat(64)}`);
    assert.deepEqual(api.volumeMounts, [{ name: "runs", mountPath: "/data/gcs", readOnly: true }]);
    assert.deepEqual(api.resources, { requests: { cpu: "250m", memory: "512Mi" }, limits: { cpu: "1", memory: "1Gi" } });
    assert.deepEqual(api.readinessProbe.httpGet, { path: "/api/health", port: 9000 });
    assert.deepEqual(env(api), {
        TM_LOG_FORMAT: "json",
        TM_RUNS_DIR: "/data/gcs/runs",
        TM_REVIEWS_DIR: "/tmp/reviews",
        TM_REVIEW_LOG_MAX_BYTES: "1000000",
        TM_API_KEY: apiKey,
        TM_JOB_FORM_URL: "https://jobs.34-1-2-3.sslip.io/jobs/new",
    });
    assert.deepEqual(find(serviceType, "review-api").spec.ports, [{ name: "http", port: 9000, targetPort: 9000 }]);
    assert.equal(find(serviceType, "review-api").metadata.annotations, undefined);
});

test("only review-app pods reach review-api on 9000", async () => {
    const { find } = await build();
    assert.deepEqual(find("kubernetes:networking.k8s.io/v1:NetworkPolicy", "review-api").spec, {
        podSelector: { matchLabels: { "app.kubernetes.io/name": "review-api" } },
        policyTypes: ["Ingress"],
        ingress: [{
            from: [{ podSelector: { matchLabels: { "app.kubernetes.io/name": "review-app" } } }],
            ports: [{ protocol: "TCP", port: 9000 }],
        }],
    });
});

test("review-app forwards to review-api by full name and is ready on /", async () => {
    const { find } = await build();
    const deployment = find(deploymentType, "review-app");
    assert.equal(deployment.spec.replicas, 2);
    assert.equal(deployment.spec.strategy.rollingUpdate.maxUnavailable, 0);
    assert.equal(deployment.spec.template.spec.serviceAccountName, "review-app");
    const [frontend] = deployment.spec.template.spec.containers;
    assert.equal(frontend.image, `${registry}/frontend@sha256:${"b".repeat(64)}`);
    assert.deepEqual(env(frontend), {
        API_UPSTREAM: "http://review-api.trustmerge.svc.cluster.local:9000",
        API_KEY: apiKey,
    });
    assert.deepEqual(frontend.readinessProbe.httpGet, { path: "/", port: 80 });
    assert.deepEqual(frontend.resources, { requests: { cpu: "100m", memory: "128Mi" }, limits: { cpu: "1", memory: "512Mi" } });
    assert.deepEqual(find("kubernetes:policy/v1:PodDisruptionBudget", "review-app").spec, {
        minAvailable: 1,
        selector: { matchLabels: { "app.kubernetes.io/name": "review-app" } },
    });
});

test("jobs-web dispatches Kubernetes Jobs from the mounted template", async () => {
    const { find } = await build();
    const deployment = find(deploymentType, "jobs-web");
    assert.equal(deployment.spec.replicas, 2);
    assert.equal(deployment.spec.strategy.rollingUpdate.maxUnavailable, 0);
    const pod = deployment.spec.template.spec;
    assert.equal(pod.serviceAccountName, "jobs-web");
    assert.deepEqual(pod.nodeSelector, { "trustmerge.dev/pool": "general" });
    assert.deepEqual(pod.volumes, [
        { name: "ms4-worker-job", configMap: { name: "ms4-worker-job" } },
        {
            name: "kube-api-access",
            projected: {
                sources: [
                    { serviceAccountToken: { path: "token", expirationSeconds: 3600 } },
                    { configMap: { name: "kube-root-ca.crt", items: [{ key: "ca.crt", path: "ca.crt" }] } },
                    { downwardAPI: { items: [{ path: "namespace", fieldRef: { apiVersion: "v1", fieldPath: "metadata.namespace" } }] } },
                ],
            },
        },
    ]);
    const [frontend, api] = pod.containers;
    assert.equal(frontend.name, "frontend");
    assert.equal(frontend.image, `${registry}/frontend@sha256:${"b".repeat(64)}`);
    assert.deepEqual(env(frontend), { API_UPSTREAM: "http://127.0.0.1:9000" });
    assert.deepEqual(frontend.resources, { requests: { cpu: "100m", memory: "128Mi" }, limits: { cpu: "1", memory: "512Mi" } });
    assert.equal(frontend.readinessProbe, undefined);
    assert.equal(frontend.volumeMounts, undefined);
    assert.equal(api.name, "api");
    assert.equal(api.image, `${registry}/api@sha256:${"a".repeat(64)}`);
    assert.deepEqual(api.readinessProbe.httpGet, { path: "/api/health", port: 9000 });
    assert.deepEqual(api.resources, { requests: { cpu: "250m", memory: "512Mi" }, limits: { cpu: "1", memory: "2Gi" } });
    assert.deepEqual(api.volumeMounts, [
        { name: "ms4-worker-job", mountPath: "/etc/trustmerge/ms4-worker-job", readOnly: true },
        { name: "kube-api-access", mountPath: "/var/run/secrets/kubernetes.io/serviceaccount", readOnly: true },
    ]);
    assert.deepEqual(env(api), {
        TM_CLOUD_TRUSTED_ORIGINS: "https://jobs.34-1-2-3.sslip.io",
        TM_JOBS_ENABLED: "true",
        TM_EXTRACT_ENABLED: "false",
        TM_REVIEW_LOG_MAX_BYTES: "262144",
        TM_CLOUD_PROJECT: "trustmerge",
        TM_CLOUD_DATABASE: "trustmerge-ms4-demo",
        TM_CLOUD_BUCKET: "trustmerge-ms4-demo-587577989771",
        TM_K8S_JOB_NAMESPACE: "ms4-jobs",
        TM_K8S_JOB_TEMPLATE: "/etc/trustmerge/ms4-worker-job/job.json",
        TM_CLOUD_JEV_SECRET_VERSION: "3",
        TM_CLOUD_MAX_EXECUTIONS: "30",
        TM_DEMO_ENDS_AT: "2027-01-31T23:59:59Z",
    });
    assert.ok(!("TM_CLOUD_JOB_NAME" in env(api)));
    assert.deepEqual(find("kubernetes:policy/v1:PodDisruptionBudget", "jobs-web").spec.minAvailable, 1);
});

test("no pod automounts a token; only the jobs-web api container mounts the projected one", async () => {
    const { all, find } = await build();
    for (const name of ["review-app", "review-api", "mcp", "jobs-web"]) {
        assert.equal(find(deploymentType, name).spec.template.spec.automountServiceAccountToken, false, name);
    }
    const mounts = all.filter((r) => r.type === deploymentType).flatMap((r) =>
        r.inputs.spec.template.spec.containers.flatMap((c: { name: string; volumeMounts?: { name: string }[] }) =>
            (c.volumeMounts ?? []).filter((m) => m.name === "kube-api-access").map(() => `${r.name}/${c.name}`)));
    assert.deepEqual(mounts, ["jobs-web/api"]);
    const projected = all.filter((r) => r.type === deploymentType && r.name !== "jobs-web").flatMap((r) =>
        (r.inputs.spec.template.spec.volumes ?? []).filter((v: { projected?: unknown }) => v.projected));
    assert.deepEqual(projected, []);
});

test("jobs-web rolls when the exact worker Job template changes", async () => {
    async function workerJobHash(overrides: Record<string, string> = {}) {
        const { find } = await build(overrides);
        const json = find("kubernetes:core/v1:ConfigMap", "ms4-worker-job").data["job.json"];
        const hash = find(deploymentType, "jobs-web").spec.template.metadata.annotations["trustmerge.dev/worker-job-sha256"];
        assert.equal(hash, createHash("sha256").update(json).digest("hex"));
        return hash;
    }

    const original = await workerJobHash();
    assert.equal(await workerJobHash(), original);
    assert.notEqual(await workerJobHash({ workerDigest: "e".repeat(64) }), original);
    assert.notEqual(await workerJobHash({ jevSecretVersion: "4" }), original);
    assert.notEqual(await workerJobHash({ demoEndsAt: "2027-02-28T23:59:59Z" }), original);
});

test("demoEndsAt reaches the jobs-web API and the worker unchanged, including an offset or a past time", async () => {
    for (const demoEndsAt of ["2027-01-31T18:59:59-05:00", "2020-01-01T00:00:00Z"]) {
        const { find } = await build({ demoEndsAt });
        const [, api] = find(deploymentType, "jobs-web").spec.template.spec.containers;
        assert.equal(env(api).TM_DEMO_ENDS_AT, demoEndsAt);
        const job = JSON.parse(find("kubernetes:core/v1:ConfigMap", "ms4-worker-job").data["job.json"]);
        assert.equal(env(job.spec.template.spec.containers[0]).TM_DEMO_ENDS_AT, demoEndsAt);
    }
});

test("the ms4-worker-job template matches the admission contract", async () => {
    const { find, outputs } = await build();
    const job = JSON.parse(find("kubernetes:core/v1:ConfigMap", "ms4-worker-job").data["job.json"]);
    assert.equal(job.apiVersion, "batch/v1");
    assert.equal(job.kind, "Job");
    assert.deepEqual(job.metadata, { name: "", namespace: "ms4-jobs" });
    assert.equal(job.spec.completions, 1);
    assert.equal(job.spec.parallelism, 1);
    assert.equal(job.spec.backoffLimit, 0);
    assert.equal(job.spec.activeDeadlineSeconds, 900);
    assert.equal(job.spec.ttlSecondsAfterFinished, 3600);
    assert.deepEqual(job.spec.template.metadata.annotations, { "cluster-autoscaler.kubernetes.io/safe-to-evict": "false" });
    const pod = job.spec.template.spec;
    assert.equal(pod.serviceAccountName, "ms4-worker");
    assert.equal(pod.restartPolicy, "Never");
    assert.deepEqual(pod.nodeSelector, { "trustmerge.dev/pool": "batch" });
    assert.deepEqual(pod.tolerations, [{ key: "trustmerge.dev/batch", operator: "Equal", value: "true", effect: "NoSchedule" }]);
    assert.equal(pod.volumes, undefined);
    assert.equal(pod.containers.length, 1);
    const [worker] = pod.containers;
    assert.equal(worker.image, `${registry}/ms4-worker@sha256:${"d".repeat(64)}`);
    assert.deepEqual(worker.command, ["tm-worker"]);
    assert.deepEqual(worker.args, ["run-cloud"]);
    assert.deepEqual(worker.resources, { requests: { cpu: "3", memory: "14Gi" }, limits: { cpu: "4", memory: "16Gi" } });
    assert.equal(worker.envFrom, undefined);
    assert.ok(!worker.env.some((entry: { name: string }) => entry.name === "TM_CLOUD_JOB_ID"));
    assert.deepEqual(env(worker), {
        TM_CLOUD_PROJECT: "trustmerge",
        TM_CLOUD_DATABASE: "trustmerge-ms4-demo",
        TM_CLOUD_BUCKET: "trustmerge-ms4-demo-587577989771",
        TM_DEMO_ENDS_AT: "2027-01-31T23:59:59Z",
        TM_CLOUD_JEV_SECRET_VERSION: "3",
        TM_BENCH: "/data/raw/madi",
        TM_BASELINE_DATA_DIR: "/fixtures/baseline_small/data",
        TM_BASELINE_MAPPING: "/fixtures/baseline_small/schema_mapping.csv",
    });
    assert.deepEqual(outputs.workerEnvNames, Object.keys(env(worker)));
});

test("Jev off omits its env entry and leaves only non-empty worker env values", async () => {
    const { find } = await build({ jevSecretVersion: "" });
    const job = JSON.parse(find("kubernetes:core/v1:ConfigMap", "ms4-worker-job").data["job.json"]);
    const [worker] = job.spec.template.spec.containers;
    const workerEnv: { name: string; value: unknown }[] = worker.env;
    assert.equal(workerEnv.length, 7);
    for (const { name, value } of workerEnv) {
        assert.notEqual(name, "TM_CLOUD_JEV_SECRET_VERSION");
        assert.ok(typeof value === "string" && value.length > 0, name);
    }
    const [, api] = find(deploymentType, "jobs-web").spec.template.spec.containers;
    assert.ok(!("TM_CLOUD_JEV_SECRET_VERSION" in env(api)));
});

test("mcp checks Google ID tokens and calls the API through review-app", async () => {
    const { find } = await build();
    const deployment = find(deploymentType, "mcp");
    assert.equal(deployment.spec.replicas, 1);
    assert.equal(deployment.spec.strategy.rollingUpdate.maxUnavailable, 0);
    const pod = deployment.spec.template.spec;
    assert.equal(pod.serviceAccountName, "mcp");
    assert.deepEqual(pod.nodeSelector, { "trustmerge.dev/pool": "general" });
    const [mcp] = pod.containers;
    assert.equal(mcp.image, `${registry}/mcp@sha256:${"c".repeat(64)}`);
    assert.deepEqual(mcp.args, ["--transport", "streamable-http"]);
    assert.deepEqual(mcp.readinessProbe.httpGet, { path: "/healthz", port: 8080 });
    assert.deepEqual(mcp.resources, { requests: { cpu: "100m", memory: "256Mi" }, limits: { cpu: "1", memory: "512Mi" } });
    assert.deepEqual(env(mcp), {
        TM_MCP_HOST: { fieldRef: { fieldPath: "status.podIP" } },
        PORT: "8080",
        TM_API_URL: "http://review-app.trustmerge.svc.cluster.local",
        TM_APP_URL: "https://app.34-1-2-3.sslip.io",
        TM_MCP_ALLOWED_HOSTS: "mcp.34-1-2-3.sslip.io",
        TM_MCP_AUTH: "google",
        TM_MCP_AUDIENCES: "https://mcp.34-1-2-3.sslip.io",
        TM_MCP_ALLOWED_PRINCIPALS: "ana@example.com,bo@example.org",
    });
    assert.equal(find(serviceType, "mcp").spec.ports[0].port, 8080);
});

test("backends carry their health checks and timeouts", async () => {
    const { find } = await build();
    for (const [name, port, path, timeout] of [
        ["review-app", 80, "/", 300],
        ["jobs-web", 80, "/api/health", 300],
        ["mcp", 8080, "/healthz", 3600],
    ] as const) {
        assert.deepEqual(find(backendType, name).spec, { timeoutSec: timeout, healthCheck: { type: "HTTP", requestPath: path, port } });
        const service = find(serviceType, name);
        assert.deepEqual(service.metadata.annotations, {
            "cloud.google.com/neg": "{\"ingress\":true}",
            "cloud.google.com/backend-config": `{"default":"${name}"}`,
        });
        assert.deepEqual(service.spec.selector, { "app.kubernetes.io/name": name });
        assert.deepEqual(service.spec.ports, [{ name: "http", port, targetPort: port }]);
    }
});

test("one HTTPS Ingress on the static IP; the jobs host only with publicAccess", async () => {
    const open = await build();
    assert.deepEqual(open.find("kubernetes:networking.gke.io/v1:ManagedCertificate", "trustmerge").spec, {
        domains: ["app.34-1-2-3.sslip.io", "jobs.34-1-2-3.sslip.io", "mcp.34-1-2-3.sslip.io"],
    });
    assert.deepEqual(open.find("kubernetes:networking.gke.io/v1beta1:FrontendConfig", "trustmerge").spec, {
        redirectToHttps: { enabled: true },
    });
    const ingress = open.find("kubernetes:networking.k8s.io/v1:Ingress", "trustmerge");
    assert.deepEqual(ingress.metadata.annotations, {
        "kubernetes.io/ingress.class": "gce",
        "kubernetes.io/ingress.global-static-ip-name": "trustmerge-gke",
        "networking.gke.io/managed-certificates": "trustmerge",
        "networking.gke.io/v1beta1.FrontendConfig": "trustmerge",
    });
    const hosts = (inputs: any) => inputs.spec.rules.map((rule: any) =>
        [rule.host, rule.http.paths[0].backend.service.name, rule.http.paths[0].backend.service.port.number]);
    assert.deepEqual(hosts(ingress), [
        ["app.34-1-2-3.sslip.io", "review-app", 80],
        ["jobs.34-1-2-3.sslip.io", "jobs-web", 80],
        ["mcp.34-1-2-3.sslip.io", "mcp", 8080],
    ]);
    assert.equal(open.outputs.jobFormUrl, "https://jobs.34-1-2-3.sslip.io/jobs/new");

    const closed = await build({ publicAccess: "false" });
    assert.deepEqual(hosts(closed.find("kubernetes:networking.k8s.io/v1:Ingress", "trustmerge")), [
        ["app.34-1-2-3.sslip.io", "review-app", 80],
        ["mcp.34-1-2-3.sslip.io", "mcp", 8080],
    ]);
    assert.ok(!("TM_JOB_FORM_URL" in env(closed.find(deploymentType, "review-api").spec.template.spec.containers[0])));
    assert.equal(closed.outputs.jobFormUrl, "");
    assert.equal(closed.find("kubernetes:networking.gke.io/v1:ManagedCertificate", "trustmerge").spec.domains.length, 3);
});
