export const jobsNamespace = "ms4-jobs";
export const dispatcherUser = "system:serviceaccount:trustmerge:jobs-web";
export const workerImagePrefix = "us-central1-docker.pkg.dev/trustmerge/trustmerge/ms4-worker@sha256:";

const envNamePattern = /^[A-Z_][A-Z0-9_]*$/;

// Checks and normalises the worker env allowlist; TM_CLOUD_JOB_ID is always allowed.
export function workerEnvAllowlist(names: unknown): string[] {
    if (!Array.isArray(names) || names.length === 0
        || !names.every((name) => typeof name === "string" && envNamePattern.test(name))) {
        throw new Error("Set workerEnvNames to a list of upper-case environment variable names.");
    }
    return [...new Set([...names, "TM_CLOUD_JOB_ID"])].sort();
}

// CEL rules for per-job worker Jobs created by jobs-web (plan D1, guard rail).
export function workerJobValidations(envNames: string[]): { expression: string; message: string }[] {
    const allowed = envNames.map((name) => `'${name}'`).join(", ");
    const imagePattern = `^${workerImagePrefix.replace(/\./g, "\\\\.")}[0-9a-f]{64}$`;
    return [
        {
            expression: "has(variables.pod.serviceAccountName) && variables.pod.serviceAccountName == 'ms4-worker'",
            message: "Worker Jobs must run as service account ms4-worker.",
        },
        {
            expression: "size(variables.pod.containers) == 1"
                + " && (!has(variables.pod.initContainers) || size(variables.pod.initContainers) == 0)"
                + " && (!has(variables.pod.ephemeralContainers) || size(variables.pod.ephemeralContainers) == 0)",
            message: "Worker Jobs must have exactly one container.",
        },
        {
            expression: `variables.pod.containers.all(c, c.image.matches('${imagePattern}'))`,
            message: `Worker Jobs must use an image digest under ${workerImagePrefix}.`,
        },
        {
            expression: "has(object.spec.backoffLimit) && object.spec.backoffLimit == 0",
            message: "Worker Jobs must set backoffLimit 0.",
        },
        {
            expression: "!has(object.spec.podFailurePolicy)",
            message: "Worker Jobs must not set podFailurePolicy.",
        },
        {
            expression: "(!has(object.spec.completions) || object.spec.completions == 1)"
                + " && (!has(object.spec.parallelism) || object.spec.parallelism == 1)",
            message: "Worker Jobs must run one completion at a time, with no other completions.",
        },
        {
            expression: "(!has(object.spec.completionMode) || object.spec.completionMode == 'NonIndexed')"
                + " && !has(object.spec.backoffLimitPerIndex)",
            message: "Worker Jobs must not use indexed completions or per-index retries.",
        },
        {
            expression: "!has(object.spec.manualSelector) || !object.spec.manualSelector",
            message: "Worker Jobs must not set a manual selector.",
        },
        {
            expression: "has(object.spec.activeDeadlineSeconds) && object.spec.activeDeadlineSeconds <= 900",
            message: "Worker Jobs must set activeDeadlineSeconds to 900 or less.",
        },
        {
            expression: "has(object.spec.ttlSecondsAfterFinished) && object.spec.ttlSecondsAfterFinished <= 3600",
            message: "Worker Jobs must set ttlSecondsAfterFinished to 3600 or less.",
        },
        {
            expression: "variables.pod.restartPolicy == 'Never'",
            message: "Worker Jobs must use restartPolicy Never.",
        },
        {
            expression: "variables.pod.containers.all(c, has(c.command) && c.command == ['tm-worker']"
                + " && has(c.args) && c.args == ['run-cloud'])",
            message: "Worker Jobs must run tm-worker run-cloud without overrides.",
        },
        {
            expression: "!has(variables.pod.nodeName)",
            message: "Worker Jobs must not set nodeName.",
        },
        {
            expression: "has(variables.pod.nodeSelector) && variables.pod.nodeSelector == {'trustmerge.dev/pool': 'batch'}",
            message: "Worker Jobs must select only the batch node pool.",
        },
        {
            expression: "!has(variables.pod.affinity)",
            message: "Worker Jobs must not set affinity.",
        },
        {
            expression: "!has(variables.pod.volumes) || size(variables.pod.volumes) == 0",
            message: "Worker Jobs must not mount volumes, including hostPath.",
        },
        {
            expression: "!has(variables.pod.hostNetwork) || !variables.pod.hostNetwork",
            message: "Worker Jobs must not use hostNetwork.",
        },
        {
            expression: "variables.pod.containers.all(c, !has(c.securityContext)"
                + " || !has(c.securityContext.privileged) || !c.securityContext.privileged)",
            message: "Worker Jobs must not run privileged containers.",
        },
        {
            expression: "variables.pod.containers.all(c, !has(c.lifecycle) && !has(c.startupProbe)"
                + " && !has(c.livenessProbe) && !has(c.readinessProbe))",
            message: "Worker Jobs must not set lifecycle hooks or probes.",
        },
        {
            expression: "variables.pod.containers.all(c, !has(c.envFrom) || size(c.envFrom) == 0)",
            message: "Worker Jobs must not use envFrom.",
        },
        {
            expression: `variables.pod.containers.all(c, !has(c.env) || c.env.all(e, e.name in [${allowed}]))`,
            message: "Worker Jobs may only set allowlisted environment variables.",
        },
        {
            expression: "variables.pod.containers.all(c, !has(c.env) || c.env.all(e, has(e.value) && !has(e.valueFrom)))",
            message: "Worker Jobs must use literal environment values, not valueFrom. The API server drops empty values, so they count as missing.",
        },
        {
            expression: "variables.pod.containers.all(c, has(c.resources) && has(c.resources.requests)"
                + " && 'cpu' in c.resources.requests && 'memory' in c.resources.requests"
                + " && quantity(c.resources.requests['cpu']).compareTo(quantity('3')) == 0"
                + " && quantity(c.resources.requests['memory']).compareTo(quantity('14Gi')) == 0)",
            message: "Worker Jobs must request exactly 3 CPU and 14Gi memory.",
        },
        {
            expression: "variables.pod.containers.all(c, has(c.resources) && has(c.resources.limits)"
                + " && 'cpu' in c.resources.limits && 'memory' in c.resources.limits"
                + " && quantity(c.resources.limits['cpu']).compareTo(quantity('4')) <= 0"
                + " && quantity(c.resources.limits['memory']).compareTo(quantity('16Gi')) <= 0)",
            message: "Worker Jobs must set limits of at most 4 CPU and 16Gi memory.",
        },
    ];
}
