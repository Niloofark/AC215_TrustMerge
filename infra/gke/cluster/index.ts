import * as gcp from "@pulumi/gcp";
import * as k8s from "@pulumi/kubernetes";
import * as pulumi from "@pulumi/pulumi";
import {
    dispatcherUser, jobsNamespace, workerEnvAllowlist, workerJobValidations,
} from "./admission";

const config = new pulumi.Config();
const project = new pulumi.Config("gcp").get("project") ?? "trustmerge";
const region = "us-central1";
const zone = "us-central1-a";

if (project !== "trustmerge") {
    throw new Error("This production cluster must use the trustmerge project.");
}
const apiKeyVersion = config.require("apiKeyVersion");
if (!/^[1-9][0-9]*$/.test(apiKeyVersion)) {
    throw new Error("Set apiKeyVersion to a numeric Secret Manager version.");
}
const workerEnvNames = workerEnvAllowlist(config.requireObject<unknown>("workerEnvNames"));

const protect = { protect: true };
const workloadPool = `${project}.svc.id.goog`;
const accountEmail = (name: string) => `${name}@${project}.iam.gserviceaccount.com`;

const apis = ["container"].map((api) => new gcp.projects.Service(api, {
    project,
    service: `${api}.googleapis.com`,
    disableOnDestroy: false,
}));

const network = new gcp.compute.Network("trustmerge-production", {
    project,
    name: "trustmerge-production",
    autoCreateSubnetworks: false,
    routingMode: "REGIONAL",
}, { ...protect, dependsOn: apis });

const subnet = new gcp.compute.Subnetwork("trustmerge-production-gke", {
    project,
    name: "trustmerge-production-gke",
    region,
    network: network.id,
    ipCidrRange: "10.77.0.0/24",
    privateIpGoogleAccess: true,
    secondaryIpRanges: [
        { rangeName: "gke-pods", ipCidrRange: "10.78.0.0/17" },
        { rangeName: "gke-services", ipCidrRange: "10.78.128.0/20" },
    ],
}, protect);

// NAT gives every private node on this subnet internet egress.
const router = new gcp.compute.Router("trustmerge-production-gke", {
    project,
    name: "trustmerge-production-gke",
    region,
    network: network.id,
});
new gcp.compute.RouterNat("trustmerge-production-gke", {
    project,
    name: "trustmerge-production-gke",
    region,
    router: router.name,
    natIpAllocateOption: "AUTO_ONLY",
    sourceSubnetworkIpRangesToNat: "LIST_OF_SUBNETWORKS",
    subnetworks: [{ name: subnet.id, sourceIpRangesToNats: ["ALL_IP_RANGES"] }],
    logConfig: { enable: true, filter: "ERRORS_ONLY" },
});

const nodeAccount = new gcp.serviceaccount.Account("tm-gke-nodes", {
    project,
    accountId: "tm-gke-nodes",
    displayName: "TrustMerge GKE nodes",
});
// Project-level reader, because the step-0 grants cannot set repository IAM.
const nodeRoles = ["roles/container.defaultNodeServiceAccount", "roles/artifactregistry.reader"].map((role) =>
    new gcp.projects.IAMMember(`tm-gke-nodes-${role.split("/")[1]}`, {
        project,
        role,
        member: pulumi.interpolate`serviceAccount:${nodeAccount.email}`,
    }));

const cluster = new gcp.container.Cluster("trustmerge", {
    project,
    name: "trustmerge",
    location: zone,
    network: network.id,
    subnetwork: subnet.id,
    removeDefaultNodePool: true,
    initialNodeCount: 1,
    deletionProtection: true,
    releaseChannel: { channel: "REGULAR" },
    datapathProvider: "ADVANCED_DATAPATH",
    workloadIdentityConfig: { workloadPool },
    addonsConfig: { gcsFuseCsiDriverConfig: { enabled: true } },
    // Public endpoint without authorized networks is an accepted risk (plan D6).
    privateClusterConfig: { enablePrivateNodes: true, enablePrivateEndpoint: false },
    // The temporary default pool also runs as tm-gke-nodes, not the Compute Engine default account.
    nodeConfig: { serviceAccount: nodeAccount.email, oauthScopes: ["https://www.googleapis.com/auth/cloud-platform"] },
    ipAllocationPolicy: {
        clusterSecondaryRangeName: "gke-pods",
        servicesSecondaryRangeName: "gke-services",
    },
    maintenancePolicy: { dailyMaintenanceWindow: { startTime: "03:00" } },
}, { ...protect, dependsOn: [...apis, ...nodeRoles], ignoreChanges: ["nodeConfig"] });

function nodePool(name: string, machineType: string, minNodeCount: number, maxNodeCount: number,
    taints: gcp.types.input.container.NodePoolNodeConfigTaint[]): gcp.container.NodePool {
    return new gcp.container.NodePool(name, {
        project,
        name,
        cluster: cluster.name,
        location: zone,
        initialNodeCount: minNodeCount,
        autoscaling: { minNodeCount, maxNodeCount },
        management: { autoRepair: true, autoUpgrade: true },
        nodeConfig: {
            machineType,
            diskSizeGb: 50,
            diskType: "pd-balanced",
            serviceAccount: nodeAccount.email,
            oauthScopes: ["https://www.googleapis.com/auth/cloud-platform"],
            workloadMetadataConfig: { mode: "GKE_METADATA" },
            labels: { "trustmerge.dev/pool": name },
            taints,
        },
    }, { dependsOn: nodeRoles, ignoreChanges: ["initialNodeCount"] });
}

const generalPool = nodePool("general", "e2-standard-2", 2, 4, []);
nodePool("batch", "e2-highmem-4", 0, 3,
    [{ key: "trustmerge.dev/batch", value: "true", effect: "NO_SCHEDULE" }]);

const staticIp = new gcp.compute.GlobalAddress("trustmerge-gke", {
    project,
    name: "trustmerge-gke",
}, protect);

// Kubeconfig uses the gke-gcloud-auth-plugin exec plugin, so it holds no tokens.
const kubeconfig = pulumi.all([cluster.endpoint, cluster.masterAuth]).apply(([endpoint, auth]) => JSON.stringify({
    apiVersion: "v1",
    kind: "Config",
    clusters: [{ name: "trustmerge", cluster: { server: `https://${endpoint}`, "certificate-authority-data": auth.clusterCaCertificate } }],
    contexts: [{ name: "trustmerge", context: { cluster: "trustmerge", user: "trustmerge" } }],
    "current-context": "trustmerge",
    users: [{
        name: "trustmerge",
        user: {
            exec: {
                apiVersion: "client.authentication.k8s.io/v1beta1",
                command: "gke-gcloud-auth-plugin",
                installHint: "Install gke-gcloud-auth-plugin with gcloud components install gke-gcloud-auth-plugin.",
                provideClusterInfo: true,
            },
        },
    }],
}));
const provider = new k8s.Provider("trustmerge", { kubeconfig }, { dependsOn: [generalPool] });
const k8sOpts = { provider };

const trustmergeNamespace = new k8s.core.v1.Namespace("trustmerge", {
    metadata: { name: "trustmerge" },
}, k8sOpts);
// Pod Security baseline blocks host namespaces, host ports and added capabilities.
const workerNamespace = new k8s.core.v1.Namespace(jobsNamespace, {
    metadata: { name: jobsNamespace, labels: { "pod-security.kubernetes.io/enforce": "baseline" } },
}, k8sOpts);

// Kubernetes service accounts, with their Google accounts where they have one.
const serviceAccounts: [string, k8s.core.v1.Namespace, string | undefined][] = [
    ["review-app", trustmergeNamespace, undefined],
    ["review-api", trustmergeNamespace, accountEmail("tm-run")],
    ["jobs-web", trustmergeNamespace, accountEmail("trustmerge-ms4-jobs")],
    ["mcp", trustmergeNamespace, undefined],
    ["ms4-worker", workerNamespace, accountEmail("trustmerge-ms4-worker")],
];
for (const [name, namespace, googleAccount] of serviceAccounts) {
    new k8s.core.v1.ServiceAccount(name, {
        metadata: {
            name,
            namespace: namespace.metadata.name,
            ...(googleAccount ? { annotations: { "iam.gke.io/gcp-service-account": googleAccount } } : {}),
        },
    }, k8sOpts);
    if (googleAccount) {
        new gcp.serviceaccount.IAMMember(`${name}-workload-identity`, {
            serviceAccountId: `projects/${project}/serviceAccounts/${googleAccount}`,
            role: "roles/iam.workloadIdentityUser",
            member: pulumi.interpolate`serviceAccount:${workloadPool}[${namespace.metadata.name}/${name}]`,
        }, { dependsOn: [cluster] });
    }
}

const apiKey = gcp.secretmanager.getSecretVersionOutput({
    project,
    secret: "trustmerge-api-key",
    version: apiKeyVersion,
});
new k8s.core.v1.Secret("api-key", {
    metadata: { name: "api-key", namespace: trustmergeNamespace.metadata.name },
    type: "Opaque",
    stringData: { value: pulumi.secret(apiKey.secretData) },
}, { ...k8sOpts, additionalSecretOutputs: ["data", "stringData"] });

// Release identity rights in trustmerge (contract C7), plus the worker Job template ConfigMap.
const rolloutVerbs = ["get", "list", "watch", "patch"];
new k8s.rbac.v1.Role("release-rollout", {
    metadata: { name: "release-rollout", namespace: trustmergeNamespace.metadata.name },
    rules: [
        { apiGroups: ["apps"], resources: ["deployments"], verbs: [...rolloutVerbs, "update"] },
        { apiGroups: [""], resources: ["services"], verbs: rolloutVerbs },
        { apiGroups: ["networking.k8s.io"], resources: ["networkpolicies", "ingresses"], verbs: rolloutVerbs },
        { apiGroups: ["policy"], resources: ["poddisruptionbudgets"], verbs: rolloutVerbs },
        { apiGroups: ["networking.gke.io"], resources: ["managedcertificates", "frontendconfigs"], verbs: rolloutVerbs },
        { apiGroups: ["cloud.google.com"], resources: ["backendconfigs"], verbs: rolloutVerbs },
        // The provider may use update; list and watch by name require a metadata.name field selector.
        { apiGroups: [""], resources: ["configmaps"], resourceNames: ["ms4-worker-job"], verbs: [...rolloutVerbs, "update"] },
        // Pulumi observes rollout readiness without modifying these resources.
        { apiGroups: [""], resources: ["pods", "events"], verbs: ["get", "list", "watch"] },
        { apiGroups: ["apps"], resources: ["replicasets"], verbs: ["get", "list", "watch"] },
        // The deployment awaiter subscribes even when no pod mounts a claim.
        { apiGroups: [""], resources: ["persistentvolumeclaims"], verbs: ["get", "list", "watch"] },
    ],
}, k8sOpts);
new k8s.rbac.v1.RoleBinding("release-rollout", {
    metadata: { name: "release-rollout", namespace: trustmergeNamespace.metadata.name },
    roleRef: { apiGroup: "rbac.authorization.k8s.io", kind: "Role", name: "release-rollout" },
    subjects: [{ apiGroup: "rbac.authorization.k8s.io", kind: "User", name: accountEmail("tm-github-release") }],
}, k8sOpts);

// jobs-web may only create and read worker Jobs (plan D1).
new k8s.rbac.v1.Role("job-dispatcher", {
    metadata: { name: "job-dispatcher", namespace: workerNamespace.metadata.name },
    rules: [{ apiGroups: ["batch"], resources: ["jobs"], verbs: ["create", "get"] }],
}, k8sOpts);
new k8s.rbac.v1.RoleBinding("job-dispatcher", {
    metadata: { name: "job-dispatcher", namespace: workerNamespace.metadata.name },
    roleRef: { apiGroup: "rbac.authorization.k8s.io", kind: "Role", name: "job-dispatcher" },
    subjects: [{ kind: "ServiceAccount", name: "jobs-web", namespace: trustmergeNamespace.metadata.name }],
}, k8sOpts);

const workerJobPolicy = new k8s.admissionregistration.v1.ValidatingAdmissionPolicy("ms4-worker-job", {
    metadata: { name: "ms4-worker-job" },
    spec: {
        failurePolicy: "Fail",
        matchConstraints: {
            namespaceSelector: { matchLabels: { "kubernetes.io/metadata.name": jobsNamespace } },
            resourceRules: [{ apiGroups: ["batch"], apiVersions: ["v1"], operations: ["CREATE"], resources: ["jobs"] }],
        },
        matchConditions: [{ name: "jobs-web", expression: `request.userInfo.username == '${dispatcherUser}'` }],
        variables: [{ name: "pod", expression: "object.spec.template.spec" }],
        validations: workerJobValidations(workerEnvNames),
    },
}, k8sOpts);
new k8s.admissionregistration.v1.ValidatingAdmissionPolicyBinding("ms4-worker-job", {
    metadata: { name: "ms4-worker-job" },
    spec: {
        policyName: workerJobPolicy.metadata.name,
        validationActions: ["Deny"],
        matchResources: {
            namespaceSelector: { matchLabels: { "kubernetes.io/metadata.name": jobsNamespace } },
        },
    },
}, k8sOpts);

// Caps concurrency and cost; the Firestore counter stays the job budget.
new k8s.core.v1.ResourceQuota(jobsNamespace, {
    metadata: { name: jobsNamespace, namespace: workerNamespace.metadata.name },
    spec: { hard: { "count/jobs.batch": "30", pods: "3" } },
}, k8sOpts);

export const clusterName = cluster.name;
export const clusterLocation = cluster.location;
export const staticIpName = staticIp.name;
export const staticIpAddress = staticIp.address;
export const appNamespace = trustmergeNamespace.metadata.name;
// sslip.io resolves app., jobs. and mcp. under this name to the static IP.
export const domain = staticIp.address.apply((address) => `${address.replace(/\./g, "-")}.sslip.io`);
