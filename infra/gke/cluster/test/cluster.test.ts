import assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";
import test from "node:test";
import * as pulumi from "@pulumi/pulumi";
import { workerEnvAllowlist, workerJobValidations } from "../admission.js";

const namespace = "trustmerge-gke-cluster";
const envNames = ["TM_CLOUD_PROJECT", "TM_BENCH"];
const valid: Record<string, string> = {
    "gcp:project": "trustmerge",
    [`${namespace}:apiKeyVersion`]: "3",
    [`${namespace}:workerEnvNames`]: JSON.stringify(envNames),
};
process.env.PULUMI_CONFIG = JSON.stringify(valid);

const apiKeyValue = "test-api-key-value";
const resources: pulumi.runtime.MockResourceArgs[] = [];
const invokes: pulumi.runtime.MockCallArgs[] = [];
pulumi.runtime.setMocks({
    newResource: (args) => {
        resources.push(args);
        if (args.type === "gcp:container/cluster:Cluster") {
            return {
                id: args.name,
                state: { ...args.inputs, endpoint: "203.0.113.10", masterAuth: { clusterCaCertificate: "dGVzdC1jYQ==" } },
            };
        }
        if (args.type === "gcp:compute/globalAddress:GlobalAddress") {
            return { id: args.name, state: { ...args.inputs, address: "203.0.113.20" } };
        }
        if (args.type === "gcp:serviceaccount/account:Account") {
            return { id: args.name, state: { ...args.inputs, email: `${args.inputs.accountId}@trustmerge.iam.gserviceaccount.com` } };
        }
        return { id: args.name, state: args.inputs };
    },
    call: (args) => {
        invokes.push(args);
        if (args.token === "gcp:secretmanager/getSecretVersion:getSecretVersion") {
            return { ...args.inputs, secretData: apiKeyValue };
        }
        return args.inputs;
    },
}, namespace, "test");

test("rejects bad project and config with plain errors", () => {
    for (const [key, value, message] of [
        ["gcp:project", "other-project", /must use the trustmerge project/],
        [`${namespace}:apiKeyVersion`, "latest", /numeric Secret Manager version/],
        [`${namespace}:workerEnvNames`, JSON.stringify(["bad-name"]), /Set workerEnvNames/],
        [`${namespace}:workerEnvNames`, JSON.stringify([]), /Set workerEnvNames/],
    ] as const) {
        pulumi.runtime.setAllConfig({ ...valid, [key]: value });
        assert.throws(() => require("../index.js"), message);
    }
    const missing = { ...valid };
    delete missing[`${namespace}:apiKeyVersion`];
    pulumi.runtime.setAllConfig(missing);
    assert.throws(() => require("../index.js"), /apiKeyVersion/);
    pulumi.runtime.setAllConfig(valid);
});

test("admission fixtures deny every policy rule by its message", () => {
    const fixtures = path.join(__dirname, "..", "..", "admission-tests");
    const script = fs.readFileSync(path.join(fixtures, "run.sh"), "utf8");
    const block = script.match(/<<'CASES'\n([\s\S]*?)\nCASES\n/);
    assert.ok(block, "run.sh must list its cases");
    const cases = block[1].split("\n").map((line) => line.split("|") as [string, string]);
    assert.deepEqual(cases.map(([fixture]) => `${fixture}.yaml`).sort(),
        fs.readdirSync(fixtures).filter((file) => file.endsWith(".yaml") && file !== "valid.yaml").sort());
    const messages = workerJobValidations(workerEnvAllowlist(envNames)).map((validation) => validation.message);
    for (const [fixture, expected] of cases) {
        assert.ok(expected && messages.some((message) => message.startsWith(expected)), `${fixture} expects an unknown message`);
    }
    for (const message of messages) {
        assert.ok(cases.some(([, expected]) => message.startsWith(expected)), `no fixture for: ${message}`);
    }
});

test("creates the cluster, its network and the Kubernetes guard rails", async () => {
    const protectedResources = new Map<string, boolean>();
    await pulumi.runtime.runInPulumiStack(async () => {
        pulumi.runtime.registerStackTransformation((args) => {
            protectedResources.set(`${args.type}::${args.name}`, args.opts.protect === true);
            return undefined;
        });
        const stack = await import("../index.js");
        const outputs = await resolveOutput(pulumi.all([
            stack.clusterName, stack.clusterLocation, stack.staticIpName,
            stack.staticIpAddress, stack.appNamespace, stack.domain,
        ]));
        assert.deepEqual(outputs, ["trustmerge", "us-central1-a", "trustmerge-gke", "203.0.113.20", "trustmerge", "203-0-113-20.sslip.io"]);

        const exported = Object.entries(stack).filter(([, value]) => pulumi.Output.isInstance(value));
        assert.deepEqual(exported.map(([name]) => name).sort(),
            ["appNamespace", "clusterLocation", "clusterName", "domain", "staticIpAddress", "staticIpName"]);
        for (const [name, value] of exported) {
            assert.equal(await pulumi.isSecret(value as pulumi.Output<unknown>), false, `${name} must not be secret`);
            assert.ok(!JSON.stringify(await resolveOutput(value as pulumi.Output<unknown>)).includes(apiKeyValue));
        }
    });
    // Waits for registrations that resolve after the stack callback returns; keep this the last test.
    await pulumi.runtime.disconnect();

    const find = (type: string, name: string) => {
        const resource = resources.find((candidate) => candidate.type === type && candidate.name === name);
        assert.ok(resource, `missing ${type} ${name}`);
        return resource;
    };
    const ofType = (type: string) => resources.filter((resource) => resource.type === type);

    assert.deepEqual(ofType("gcp:projects/service:Service").map((resource) => resource.inputs.service).sort(),
        ["container.googleapis.com"]);
    assert.equal(ofType("gcp:dns/managedZone:ManagedZone").length, 0);
    assert.equal(ofType("gcp:dns/recordSet:RecordSet").length, 0);

    const network = find("gcp:compute/network:Network", "trustmerge-production");
    assert.equal(network.inputs.autoCreateSubnetworks, false);
    assert.equal(network.inputs.routingMode, "REGIONAL");

    const subnet = find("gcp:compute/subnetwork:Subnetwork", "trustmerge-production-gke");
    assert.equal(subnet.inputs.ipCidrRange, "10.77.0.0/24");
    assert.equal(subnet.inputs.privateIpGoogleAccess, true);
    assert.deepEqual(subnet.inputs.secondaryIpRanges, [
        { rangeName: "gke-pods", ipCidrRange: "10.78.0.0/17" },
        { rangeName: "gke-services", ipCidrRange: "10.78.128.0/20" },
    ]);

    const router = find("gcp:compute/router:Router", "trustmerge-production-gke");
    assert.deepEqual(router.inputs, {
        project: "trustmerge", name: "trustmerge-production-gke", region: "us-central1", network: "trustmerge-production",
    });
    const nat = find("gcp:compute/routerNat:RouterNat", "trustmerge-production-gke");
    assert.equal(nat.inputs.router, "trustmerge-production-gke");
    assert.equal(nat.inputs.region, "us-central1");
    assert.equal(nat.inputs.natIpAllocateOption, "AUTO_ONLY");
    assert.equal(nat.inputs.sourceSubnetworkIpRangesToNat, "LIST_OF_SUBNETWORKS");
    assert.deepEqual(nat.inputs.subnetworks, [{ name: "trustmerge-production-gke", sourceIpRangesToNats: ["ALL_IP_RANGES"] }]);

    assert.deepEqual(ofType("gcp:projects/iAMMember:IAMMember").map((resource) => resource.inputs.role).sort(),
        ["roles/artifactregistry.reader", "roles/container.defaultNodeServiceAccount"]);

    const cluster = find("gcp:container/cluster:Cluster", "trustmerge");
    assert.equal(cluster.inputs.location, "us-central1-a");
    assert.equal(cluster.inputs.datapathProvider, "ADVANCED_DATAPATH");
    assert.equal(cluster.inputs.deletionProtection, true);
    assert.equal(cluster.inputs.removeDefaultNodePool, true);
    assert.deepEqual(cluster.inputs.releaseChannel, { channel: "REGULAR" });
    assert.deepEqual(cluster.inputs.workloadIdentityConfig, { workloadPool: "trustmerge.svc.id.goog" });
    assert.deepEqual(cluster.inputs.addonsConfig, { gcsFuseCsiDriverConfig: { enabled: true } });
    assert.deepEqual(cluster.inputs.privateClusterConfig, { enablePrivateNodes: true, enablePrivateEndpoint: false });
    assert.deepEqual(cluster.inputs.ipAllocationPolicy, {
        clusterSecondaryRangeName: "gke-pods", servicesSecondaryRangeName: "gke-services",
    });
    assert.equal(cluster.inputs.nodeConfig.serviceAccount, "tm-gke-nodes@trustmerge.iam.gserviceaccount.com");
    assert.deepEqual(cluster.inputs.maintenancePolicy, { dailyMaintenanceWindow: { startTime: "03:00" } });

    const nodeAccount = "tm-gke-nodes@trustmerge.iam.gserviceaccount.com";
    const general = find("gcp:container/nodePool:NodePool", "general");
    assert.deepEqual(general.inputs.autoscaling, { minNodeCount: 2, maxNodeCount: 4 });
    assert.equal(general.inputs.nodeConfig.machineType, "e2-standard-2");
    assert.deepEqual(general.inputs.nodeConfig.labels, { "trustmerge.dev/pool": "general" });
    assert.deepEqual(general.inputs.nodeConfig.taints, []);
    const batch = find("gcp:container/nodePool:NodePool", "batch");
    assert.deepEqual(batch.inputs.autoscaling, { minNodeCount: 0, maxNodeCount: 3 });
    assert.equal(batch.inputs.nodeConfig.machineType, "e2-highmem-4");
    assert.deepEqual(batch.inputs.nodeConfig.labels, { "trustmerge.dev/pool": "batch" });
    assert.deepEqual(batch.inputs.nodeConfig.taints, [{ key: "trustmerge.dev/batch", value: "true", effect: "NO_SCHEDULE" }]);
    for (const pool of [general, batch]) {
        assert.deepEqual(pool.inputs.management, { autoRepair: true, autoUpgrade: true });
        assert.deepEqual(pool.inputs.nodeConfig.oauthScopes, ["https://www.googleapis.com/auth/cloud-platform"]);
        assert.equal(pool.inputs.nodeConfig.diskSizeGb, 50);
        assert.equal(pool.inputs.nodeConfig.diskType, "pd-balanced");
        assert.equal(pool.inputs.nodeConfig.serviceAccount, nodeAccount);
        assert.deepEqual(pool.inputs.nodeConfig.workloadMetadataConfig, { mode: "GKE_METADATA" });
        assert.equal(pool.inputs.nodeConfig.spot, undefined);
        assert.equal(pool.inputs.nodeConfig.preemptible, undefined);
    }

    for (const [type, name] of [
        ["gcp:compute/network:Network", "trustmerge-production"],
        ["gcp:compute/subnetwork:Subnetwork", "trustmerge-production-gke"],
        ["gcp:container/cluster:Cluster", "trustmerge"],
        ["gcp:compute/globalAddress:GlobalAddress", "trustmerge-gke"],
    ]) {
        assert.equal(protectedResources.get(`${type}::${name}`), true, `${name} must be protected`);
    }

    assert.deepEqual(ofType("kubernetes:core/v1:Namespace").map((resource) => resource.inputs.metadata.name).sort(), ["ms4-jobs", "trustmerge"]);
    assert.deepEqual(find("kubernetes:core/v1:Namespace", "ms4-jobs").inputs.metadata.labels,
        { "pod-security.kubernetes.io/enforce": "baseline" });

    const accounts = Object.fromEntries(ofType("kubernetes:core/v1:ServiceAccount").map((resource) => [
        `${resource.inputs.metadata.namespace}/${resource.inputs.metadata.name}`,
        resource.inputs.metadata.annotations?.["iam.gke.io/gcp-service-account"] ?? null,
    ]));
    assert.deepEqual(accounts, {
        "trustmerge/review-app": null,
        "trustmerge/review-api": "tm-run@trustmerge.iam.gserviceaccount.com",
        "trustmerge/jobs-web": "trustmerge-ms4-jobs@trustmerge.iam.gserviceaccount.com",
        "trustmerge/mcp": null,
        "ms4-jobs/ms4-worker": "trustmerge-ms4-worker@trustmerge.iam.gserviceaccount.com",
    });
    const workloadIdentity = ofType("gcp:serviceaccount/iAMMember:IAMMember").map((resource) => [
        resource.inputs.serviceAccountId, resource.inputs.role, resource.inputs.member,
    ]);
    assert.deepEqual(workloadIdentity, [
        ["projects/trustmerge/serviceAccounts/tm-run@trustmerge.iam.gserviceaccount.com",
            "roles/iam.workloadIdentityUser", "serviceAccount:trustmerge.svc.id.goog[trustmerge/review-api]"],
        ["projects/trustmerge/serviceAccounts/trustmerge-ms4-jobs@trustmerge.iam.gserviceaccount.com",
            "roles/iam.workloadIdentityUser", "serviceAccount:trustmerge.svc.id.goog[trustmerge/jobs-web]"],
        ["projects/trustmerge/serviceAccounts/trustmerge-ms4-worker@trustmerge.iam.gserviceaccount.com",
            "roles/iam.workloadIdentityUser", "serviceAccount:trustmerge.svc.id.goog[ms4-jobs/ms4-worker]"],
    ]);

    const secretInvoke = invokes.find((call) => call.token === "gcp:secretmanager/getSecretVersion:getSecretVersion");
    assert.deepEqual(secretInvoke?.inputs, { project: "trustmerge", secret: "trustmerge-api-key", version: "3" });
    const apiKey = find("kubernetes:core/v1:Secret", "api-key");
    assert.equal(apiKey.inputs.metadata.namespace, "trustmerge");
    assert.equal(secretMockValue(apiKey.inputs.stringData.value), apiKeyValue);

    const verbs = ["get", "list", "watch", "patch"];
    const rollout = find("kubernetes:rbac.authorization.k8s.io/v1:Role", "release-rollout");
    assert.equal(rollout.inputs.metadata.namespace, "trustmerge");
    assert.deepEqual(rollout.inputs.rules, [
        { apiGroups: ["apps"], resources: ["deployments"], verbs: [...verbs, "update"] },
        { apiGroups: [""], resources: ["services"], verbs },
        { apiGroups: ["networking.k8s.io"], resources: ["networkpolicies", "ingresses"], verbs },
        { apiGroups: ["policy"], resources: ["poddisruptionbudgets"], verbs },
        { apiGroups: ["networking.gke.io"], resources: ["managedcertificates", "frontendconfigs"], verbs },
        { apiGroups: ["cloud.google.com"], resources: ["backendconfigs"], verbs },
        { apiGroups: [""], resources: ["configmaps"], resourceNames: ["ms4-worker-job"], verbs: [...verbs, "update"] },
        { apiGroups: [""], resources: ["pods", "events"], verbs: ["get", "list", "watch"] },
        { apiGroups: ["apps"], resources: ["replicasets"], verbs: ["get", "list", "watch"] },
        { apiGroups: [""], resources: ["persistentvolumeclaims"], verbs: ["get", "list", "watch"] },
    ]);
    const rolloutBinding = find("kubernetes:rbac.authorization.k8s.io/v1:RoleBinding", "release-rollout");
    assert.deepEqual(rolloutBinding.inputs.subjects, [{
        apiGroup: "rbac.authorization.k8s.io", kind: "User", name: "tm-github-release@trustmerge.iam.gserviceaccount.com",
    }]);
    assert.equal(rolloutBinding.inputs.roleRef.name, "release-rollout");

    const dispatcher = find("kubernetes:rbac.authorization.k8s.io/v1:Role", "job-dispatcher");
    assert.equal(dispatcher.inputs.metadata.namespace, "ms4-jobs");
    assert.deepEqual(dispatcher.inputs.rules, [{ apiGroups: ["batch"], resources: ["jobs"], verbs: ["create", "get"] }]);
    const dispatcherBinding = find("kubernetes:rbac.authorization.k8s.io/v1:RoleBinding", "job-dispatcher");
    assert.equal(dispatcherBinding.inputs.metadata.namespace, "ms4-jobs");
    assert.equal(dispatcherBinding.inputs.roleRef.name, "job-dispatcher");
    assert.deepEqual(dispatcherBinding.inputs.subjects, [{ kind: "ServiceAccount", name: "jobs-web", namespace: "trustmerge" }]);

    const policy = find("kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicy", "ms4-worker-job");
    assert.equal(policy.inputs.spec.failurePolicy, "Fail");
    assert.deepEqual(policy.inputs.spec.matchConstraints, {
        namespaceSelector: { matchLabels: { "kubernetes.io/metadata.name": "ms4-jobs" } },
        resourceRules: [{ apiGroups: ["batch"], apiVersions: ["v1"], operations: ["CREATE"], resources: ["jobs"] }],
    });
    assert.deepEqual(policy.inputs.spec.matchConditions, [{
        name: "jobs-web", expression: "request.userInfo.username == 'system:serviceaccount:trustmerge:jobs-web'",
    }]);
    assert.deepEqual(policy.inputs.spec.variables, [{ name: "pod", expression: "object.spec.template.spec" }]);
    const rules = (policy.inputs.spec.validations as { expression: string }[]).map((validation) => validation.expression);
    assert.deepEqual(rules, [
        "has(variables.pod.serviceAccountName) && variables.pod.serviceAccountName == 'ms4-worker'",
        "size(variables.pod.containers) == 1"
            + " && (!has(variables.pod.initContainers) || size(variables.pod.initContainers) == 0)"
            + " && (!has(variables.pod.ephemeralContainers) || size(variables.pod.ephemeralContainers) == 0)",
        "variables.pod.containers.all(c, c.image.matches('^us-central1-docker\\\\.pkg\\\\.dev/trustmerge/trustmerge/ms4-worker@sha256:[0-9a-f]{64}$'))",
        "has(object.spec.backoffLimit) && object.spec.backoffLimit == 0",
        "!has(object.spec.podFailurePolicy)",
        "(!has(object.spec.completions) || object.spec.completions == 1) && (!has(object.spec.parallelism) || object.spec.parallelism == 1)",
        "(!has(object.spec.completionMode) || object.spec.completionMode == 'NonIndexed') && !has(object.spec.backoffLimitPerIndex)",
        "!has(object.spec.manualSelector) || !object.spec.manualSelector",
        "has(object.spec.activeDeadlineSeconds) && object.spec.activeDeadlineSeconds <= 900",
        "has(object.spec.ttlSecondsAfterFinished) && object.spec.ttlSecondsAfterFinished <= 3600",
        "variables.pod.restartPolicy == 'Never'",
        "variables.pod.containers.all(c, has(c.command) && c.command == ['tm-worker'] && has(c.args) && c.args == ['run-cloud'])",
        "!has(variables.pod.nodeName)",
        "has(variables.pod.nodeSelector) && variables.pod.nodeSelector == {'trustmerge.dev/pool': 'batch'}",
        "!has(variables.pod.affinity)",
        "!has(variables.pod.volumes) || size(variables.pod.volumes) == 0",
        "!has(variables.pod.hostNetwork) || !variables.pod.hostNetwork",
        "variables.pod.containers.all(c, !has(c.securityContext) || !has(c.securityContext.privileged) || !c.securityContext.privileged)",
        "variables.pod.containers.all(c, !has(c.lifecycle) && !has(c.startupProbe) && !has(c.livenessProbe) && !has(c.readinessProbe))",
        "variables.pod.containers.all(c, !has(c.envFrom) || size(c.envFrom) == 0)",
        "variables.pod.containers.all(c, !has(c.env) || c.env.all(e, e.name in ['TM_BENCH', 'TM_CLOUD_JOB_ID', 'TM_CLOUD_PROJECT']))",
        "variables.pod.containers.all(c, !has(c.env) || c.env.all(e, has(e.value) && !has(e.valueFrom)))",
        "variables.pod.containers.all(c, has(c.resources) && has(c.resources.requests)"
            + " && 'cpu' in c.resources.requests && 'memory' in c.resources.requests"
            + " && quantity(c.resources.requests['cpu']).compareTo(quantity('3')) == 0"
            + " && quantity(c.resources.requests['memory']).compareTo(quantity('14Gi')) == 0)",
        "variables.pod.containers.all(c, has(c.resources) && has(c.resources.limits)"
            + " && 'cpu' in c.resources.limits && 'memory' in c.resources.limits"
            + " && quantity(c.resources.limits['cpu']).compareTo(quantity('4')) <= 0"
            + " && quantity(c.resources.limits['memory']).compareTo(quantity('16Gi')) <= 0)",
    ]);
    const binding = find("kubernetes:admissionregistration.k8s.io/v1:ValidatingAdmissionPolicyBinding", "ms4-worker-job");
    assert.equal(binding.inputs.spec.policyName, "ms4-worker-job");
    assert.deepEqual(binding.inputs.spec.validationActions, ["Deny"]);
    assert.deepEqual(binding.inputs.spec.matchResources, {
        namespaceSelector: { matchLabels: { "kubernetes.io/metadata.name": "ms4-jobs" } },
    });

    const quota = find("kubernetes:core/v1:ResourceQuota", "ms4-jobs");
    assert.equal(quota.inputs.metadata.namespace, "ms4-jobs");
    assert.deepEqual(quota.inputs.spec.hard, { "count/jobs.batch": "30", pods: "3" });

    const kubeProvider = find("pulumi:providers:kubernetes", "trustmerge");
    const kubeconfig = JSON.parse(kubeProvider.inputs.kubeconfig);
    assert.equal(kubeconfig.clusters[0].cluster.server, "https://203.0.113.10");
    assert.equal(kubeconfig.users[0].user.exec.command, "gke-gcloud-auth-plugin");
    assert.equal(kubeconfig.users[0].user.token, undefined);
});

function resolveOutput<T>(value: pulumi.Output<T>): Promise<T> {
    return new Promise((resolve) => {
        value.apply((resolved) => {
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
