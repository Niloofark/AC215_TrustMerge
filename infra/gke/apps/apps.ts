import { createHash } from "node:crypto";
import * as k8s from "@pulumi/kubernetes";
import * as pulumi from "@pulumi/pulumi";
import type { Settings } from "./settings";

const namespace = "trustmerge";
const jobNamespace = "ms4-jobs";
const registry = "us-central1-docker.pkg.dev/trustmerge/trustmerge";
const generalPool = { "trustmerge.dev/pool": "general" };
const workerTemplateDir = "/etc/trustmerge/ms4-worker-job";
const demoProject = "trustmerge";
const demoDatabase = "trustmerge-ms4-demo";
const demoBucket = "trustmerge-ms4-demo-587577989771";

type Env = { name: string; value: string }[];

function image(part: string, digest: string): string {
    return `${registry}/${part}@sha256:${digest}`;
}

function labels(name: string) {
    return { "app.kubernetes.io/name": name };
}

function resources(cpu: string, memory: string, limitCpu: string, limitMemory: string) {
    return { requests: { cpu, memory }, limits: { cpu: limitCpu, memory: limitMemory } };
}

function readiness(path: string, port: number) {
    return { httpGet: { path, port }, periodSeconds: 5, failureThreshold: 3 };
}

const apiKey = { secretKeyRef: { name: "api-key", key: "value" } };

// The in-cluster credentials automount would add, for one container only.
const serviceAccountDir = "/var/run/secrets/kubernetes.io/serviceaccount";
const kubeApiAccess: k8s.types.input.core.v1.Volume = {
    name: "kube-api-access",
    projected: {
        sources: [
            { serviceAccountToken: { path: "token", expirationSeconds: 3600 } },
            { configMap: { name: "kube-root-ca.crt", items: [{ key: "ca.crt", path: "ca.crt" }] } },
            { downwardAPI: { items: [{ path: "namespace", fieldRef: { apiVersion: "v1", fieldPath: "metadata.namespace" } }] } },
        ],
    },
};

// Deployment with the shared rollout, labels and node pool.
function deployment(name: string, replicas: number, pod: Partial<k8s.types.input.core.v1.PodSpec>
    & { containers: k8s.types.input.core.v1.Container[] }, opts: pulumi.CustomResourceOptions, annotations?: Record<string, string>) {
    return new k8s.apps.v1.Deployment(name, {
        metadata: { name, namespace, labels: labels(name) },
        spec: {
            replicas,
            selector: { matchLabels: labels(name) },
            strategy: { type: "RollingUpdate", rollingUpdate: { maxUnavailable: 0, maxSurge: 1 } },
            template: {
                metadata: { labels: labels(name), annotations },
                spec: { serviceAccountName: name, nodeSelector: generalPool, ...pod },
            },
        },
    }, opts);
}

// Service behind the Ingress, with container-native load balancing and its BackendConfig.
function ingressBackend(name: string, port: number, healthPath: string, timeoutSec: number, opts: pulumi.CustomResourceOptions) {
    new k8s.apiextensions.CustomResource(name, {
        apiVersion: "cloud.google.com/v1",
        kind: "BackendConfig",
        metadata: { name, namespace },
        spec: { timeoutSec, healthCheck: { type: "HTTP", requestPath: healthPath, port } },
    }, opts);
    return new k8s.core.v1.Service(name, {
        metadata: {
            name,
            namespace,
            labels: labels(name),
            annotations: {
                "cloud.google.com/neg": JSON.stringify({ ingress: true }),
                "cloud.google.com/backend-config": JSON.stringify({ default: name }),
            },
        },
        spec: { type: "ClusterIP", selector: labels(name), ports: [{ name: "http", port, targetPort: port }] },
    }, opts);
}

function pdb(name: string, opts: pulumi.CustomResourceOptions) {
    return new k8s.policy.v1.PodDisruptionBudget(name, {
        metadata: { name, namespace },
        spec: { minAvailable: 1, selector: { matchLabels: labels(name) } },
    }, opts);
}

function jevEnv(version: string): Env {
    return version ? [{ name: "TM_CLOUD_JEV_SECRET_VERSION", value: version }] : [];
}

// The worker env, as the Cloud Run job trustmerge-ms4-worker sets it today.
export function workerEnv(settings: Settings): Env {
    return [
        { name: "TM_CLOUD_PROJECT", value: demoProject },
        { name: "TM_CLOUD_DATABASE", value: demoDatabase },
        { name: "TM_CLOUD_BUCKET", value: demoBucket },
        { name: "TM_DEMO_ENDS_AT", value: settings.demoEndsAt },
        ...jevEnv(settings.jevSecretVersion),
        { name: "TM_BENCH", value: "/data/raw/madi" },
        { name: "TM_BASELINE_DATA_DIR", value: "/fixtures/baseline_small/data" },
        { name: "TM_BASELINE_MAPPING", value: "/fixtures/baseline_small/schema_mapping.csv" },
    ];
}

// See build_job in containers/api/src/trustmerge_api/jobs/k8s_dispatch.py.
export function workerJobTemplate(settings: Settings) {
    return {
        apiVersion: "batch/v1",
        kind: "Job",
        metadata: { name: "", namespace: jobNamespace },
        spec: {
            completions: 1,
            parallelism: 1,
            backoffLimit: 0,
            activeDeadlineSeconds: 900,
            ttlSecondsAfterFinished: 3600,
            template: {
                metadata: { annotations: { "cluster-autoscaler.kubernetes.io/safe-to-evict": "false" } },
                spec: {
                    serviceAccountName: "ms4-worker",
                    restartPolicy: "Never",
                    nodeSelector: { "trustmerge.dev/pool": "batch" },
                    tolerations: [{ key: "trustmerge.dev/batch", operator: "Equal", value: "true", effect: "NoSchedule" }],
                    containers: [{
                        name: "worker",
                        image: image("ms4-worker", settings.workerDigest),
                        command: ["tm-worker"],
                        args: ["run-cloud"],
                        resources: resources("3", "14Gi", "4", "16Gi"),
                        env: workerEnv(settings),
                    }],
                },
            },
        },
    };
}

export function createApps(settings: Settings, provider: k8s.Provider) {
    const opts: pulumi.CustomResourceOptions = { provider };
    const { domain, publicAccess } = settings;
    const appHost = `app.${domain}`;
    const jobsHost = `jobs.${domain}`;
    const mcpHost = `mcp.${domain}`;
    const jobFormUrl = `https://${jobsHost}/jobs/new`;

    // Review API: one pod, runs read through GCS FUSE, decisions in /tmp.
    const reviewApiEnv: k8s.types.input.core.v1.EnvVar[] = [
        { name: "TM_LOG_FORMAT", value: "json" },
        { name: "TM_RUNS_DIR", value: "/data/gcs/runs" },
        { name: "TM_REVIEWS_DIR", value: "/tmp/reviews" },
        { name: "TM_REVIEW_LOG_MAX_BYTES", value: "1000000" },
        { name: "TM_API_KEY", valueFrom: apiKey },
        ...(publicAccess ? [{ name: "TM_JOB_FORM_URL", value: jobFormUrl }] : []),
    ];
    deployment("review-api", 1, {
        automountServiceAccountToken: false,
        containers: [{
            name: "api",
            image: image("api", settings.apiDigest),
            ports: [{ name: "http", containerPort: 9000 }],
            env: reviewApiEnv,
            readinessProbe: readiness("/api/health", 9000),
            resources: resources("250m", "512Mi", "1", "1Gi"),
            volumeMounts: [{ name: "runs", mountPath: "/data/gcs", readOnly: true }],
        }],
        volumes: [{
            name: "runs",
            csi: {
                driver: "gcsfuse.csi.storage.gke.io",
                readOnly: true,
                volumeAttributes: { bucketName: "trustmerge-data", mountOptions: "implicit-dirs" },
            },
        }],
    }, opts, {
        "gke-gcsfuse/volumes": "true",
        "gke-gcsfuse/cpu-request": "50m",
        "gke-gcsfuse/memory-request": "64Mi",
        "gke-gcsfuse/ephemeral-storage-request": "256Mi",
    });
    new k8s.core.v1.Service("review-api", {
        metadata: { name: "review-api", namespace, labels: labels("review-api") },
        spec: { type: "ClusterIP", selector: labels("review-api"), ports: [{ name: "http", port: 9000, targetPort: 9000 }] },
    }, opts);
    new k8s.networking.v1.NetworkPolicy("review-api", {
        metadata: { name: "review-api", namespace },
        spec: {
            podSelector: { matchLabels: labels("review-api") },
            policyTypes: ["Ingress"],
            ingress: [{
                from: [{ podSelector: { matchLabels: labels("review-app") } }],
                ports: [{ protocol: "TCP", port: 9000 }],
            }],
        },
    }, opts);

    // Review site: nginx adds the API key and forwards /api/ to review-api.
    deployment("review-app", 2, {
        automountServiceAccountToken: false,
        containers: [{
            name: "frontend",
            image: image("frontend", settings.frontendDigest),
            ports: [{ name: "http", containerPort: 80 }],
            env: [
                { name: "API_UPSTREAM", value: `http://review-api.${namespace}.svc.cluster.local:9000` },
                { name: "API_KEY", valueFrom: apiKey },
            ],
            readinessProbe: readiness("/", 80),
            resources: resources("100m", "128Mi", "1", "512Mi"),
        }],
    }, opts);
    ingressBackend("review-app", 80, "/", 300, opts);
    pdb("review-app", opts);

    // Worker Job template, mounted into jobs-web.
    const template = workerJobTemplate(settings);
    const jobJson = JSON.stringify(template, null, 2);
    const workerJob = new k8s.core.v1.ConfigMap("ms4-worker-job", {
        metadata: { name: "ms4-worker-job", namespace },
        data: { "job.json": jobJson },
    }, opts);

    // Job form: nginx plus the API sidecar on 127.0.0.1:9000, which creates worker Jobs.
    // Only the api container gets Kubernetes credentials, through the projected volume below.
    deployment("jobs-web", 2, {
        automountServiceAccountToken: false,
        containers: [
            {
                name: "frontend",
                image: image("frontend", settings.frontendDigest),
                ports: [{ name: "http", containerPort: 80 }],
                env: [{ name: "API_UPSTREAM", value: "http://127.0.0.1:9000" }],
                resources: resources("100m", "128Mi", "1", "512Mi"),
            },
            {
                name: "api",
                image: image("api", settings.apiDigest),
                ports: [{ name: "api", containerPort: 9000 }],
                env: [
                    { name: "TM_CLOUD_TRUSTED_ORIGINS", value: `https://${jobsHost}` },
                    { name: "TM_JOBS_ENABLED", value: "true" },
                    { name: "TM_EXTRACT_ENABLED", value: "false" },
                    { name: "TM_REVIEW_LOG_MAX_BYTES", value: "262144" },
                    { name: "TM_CLOUD_PROJECT", value: demoProject },
                    { name: "TM_CLOUD_DATABASE", value: demoDatabase },
                    { name: "TM_CLOUD_BUCKET", value: demoBucket },
                    { name: "TM_K8S_JOB_NAMESPACE", value: jobNamespace },
                    { name: "TM_K8S_JOB_TEMPLATE", value: `${workerTemplateDir}/job.json` },
                    ...jevEnv(settings.jevSecretVersion),
                    { name: "TM_CLOUD_MAX_EXECUTIONS", value: "30" },
                    { name: "TM_DEMO_ENDS_AT", value: settings.demoEndsAt },
                ],
                readinessProbe: readiness("/api/health", 9000),
                resources: resources("250m", "512Mi", "1", "2Gi"),
                volumeMounts: [
                    { name: "ms4-worker-job", mountPath: workerTemplateDir, readOnly: true },
                    { name: "kube-api-access", mountPath: serviceAccountDir, readOnly: true },
                ],
            },
        ],
        volumes: [
            { name: "ms4-worker-job", configMap: { name: "ms4-worker-job" } },
            kubeApiAccess,
        ],
    }, { ...opts, dependsOn: [workerJob] }, {
        "trustmerge.dev/worker-job-sha256": createHash("sha256").update(jobJson).digest("hex"),
    });
    ingressBackend("jobs-web", 80, "/api/health", 300, opts);
    pdb("jobs-web", opts);

    // MCP over streamable HTTP; it checks Google ID tokens itself and calls the API through review-app.
    deployment("mcp", 1, {
        automountServiceAccountToken: false,
        containers: [{
            name: "mcp",
            image: image("mcp", settings.mcpDigest),
            args: ["--transport", "streamable-http"],
            ports: [{ name: "http", containerPort: 8080 }],
            env: [
                // Binds the pod IP, where the kubelet and load balancer health checks arrive.
                { name: "TM_MCP_HOST", valueFrom: { fieldRef: { fieldPath: "status.podIP" } } },
                { name: "PORT", value: "8080" },
                { name: "TM_API_URL", value: `http://review-app.${namespace}.svc.cluster.local` },
                { name: "TM_APP_URL", value: `https://${appHost}` },
                { name: "TM_MCP_ALLOWED_HOSTS", value: mcpHost },
                { name: "TM_MCP_AUTH", value: "google" },
                { name: "TM_MCP_AUDIENCES", value: `https://${mcpHost}` },
                { name: "TM_MCP_ALLOWED_PRINCIPALS", value: settings.mcpPrincipals.join(",") },
            ],
            readinessProbe: readiness("/healthz", 8080),
            resources: resources("100m", "256Mi", "1", "512Mi"),
        }],
    }, opts);
    ingressBackend("mcp", 8080, "/healthz", 3600, opts);

    // One load balancer for all hosts, on the reserved static IP, HTTPS only.
    new k8s.apiextensions.CustomResource("trustmerge", {
        apiVersion: "networking.gke.io/v1",
        kind: "ManagedCertificate",
        metadata: { name: "trustmerge", namespace },
        spec: { domains: [appHost, jobsHost, mcpHost] },
    }, opts);
    new k8s.apiextensions.CustomResource("trustmerge", {
        apiVersion: "networking.gke.io/v1beta1",
        kind: "FrontendConfig",
        metadata: { name: "trustmerge", namespace },
        spec: { redirectToHttps: { enabled: true } },
    }, opts);
    const rule = (host: string, service: string, port: number) => ({
        host,
        http: { paths: [{ path: "/", pathType: "Prefix", backend: { service: { name: service, port: { number: port } } } }] },
    });
    new k8s.networking.v1.Ingress("trustmerge", {
        metadata: {
            name: "trustmerge",
            namespace,
            annotations: {
                "kubernetes.io/ingress.class": "gce",
                "kubernetes.io/ingress.global-static-ip-name": settings.staticIpName,
                "networking.gke.io/managed-certificates": "trustmerge",
                "networking.gke.io/v1beta1.FrontendConfig": "trustmerge",
            },
        },
        spec: {
            rules: [
                rule(appHost, "review-app", 80),
                ...(publicAccess ? [rule(jobsHost, "jobs-web", 80)] : []),
                rule(mcpHost, "mcp", 8080),
            ],
        },
    }, opts);

    return {
        appUrl: `https://${appHost}`,
        jobFormUrl: publicAccess ? jobFormUrl : "",
        mcpUrl: `https://${mcpHost}/mcp`,
        workerEnvNames: template.spec.template.spec.containers[0].env.map((env) => env.name),
    };
}

// Pins the context and lets ConfigMap data change in place, so a release updates ms4-worker-job instead of replacing it.
export function providerArgs(context: string): k8s.ProviderArgs {
    // Use ambient credentials without persisting the SDK's machine-specific KUBECONFIG path.
    return { context, kubeconfig: "", enableConfigMapMutable: true };
}
