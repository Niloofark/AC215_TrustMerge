export interface Settings {
    clusterName: string;
    clusterLocation: string;
    staticIpName: string;
    domain: string;
    apiDigest: string;
    frontendDigest: string;
    mcpDigest: string;
    workerDigest: string;
    jevSecretVersion: string;
    demoEndsAt: string;
    publicAccess: boolean;
    mcpPrincipals: string[];
}

// Reads config by key; get returns undefined for unset keys.
export interface ConfigSource {
    get(key: string): string | undefined;
}

function required(config: ConfigSource, key: string): string {
    const value = config.get(key)?.trim();
    if (!value) {
        throw new Error(`Set the ${key} config value.`);
    }
    return value;
}

function digest(config: ConfigSource, key: string): string {
    const value = required(config, key);
    if (!/^[0-9a-f]{64}$/.test(value)) {
        throw new Error(`Set ${key} to the 64 hex characters of the published Artifact Registry image digest.`);
    }
    return value;
}

export function readSettings(config: ConfigSource): Settings {
    const clusterName = required(config, "clusterName");
    if (clusterName !== "trustmerge") {
        throw new Error("This stack only deploys to the GKE cluster trustmerge.");
    }
    const clusterLocation = required(config, "clusterLocation");
    if (!/^us-central1(-[a-f])?$/.test(clusterLocation)) {
        throw new Error("clusterLocation must be in us-central1.");
    }
    const staticIpName = required(config, "staticIpName");
    if (!/^[a-z]([-a-z0-9]*[a-z0-9])?$/.test(staticIpName)) {
        throw new Error("staticIpName must be a Compute Engine resource name.");
    }
    const domain = config.get("domain")?.toLowerCase() ?? "";
    const labels = domain.split(".");
    // Leave room for the longest Ingress prefix, jobs., in the 253-character hostname limit.
    if (`jobs.${domain}`.length > 253 || /\s/.test(domain) || !/[a-z]/.test(labels.at(-1) ?? "")
        || !labels.every((label) => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) {
        throw new Error("domain must be a plain hostname such as 34-1-2-3.sslip.io.");
    }
    const jevSecretVersion = config.get("jevSecretVersion")?.trim() ?? "";
    if (jevSecretVersion && !/^[1-9][0-9]*$/.test(jevSecretVersion)) {
        throw new Error("jevSecretVersion must be empty or a numbered secret version.");
    }
    const demoEndsAt = required(config, "demoEndsAt");
    if (!/(Z|[+-]\d{2}:\d{2})$/.test(demoEndsAt) || Number.isNaN(Date.parse(demoEndsAt))) {
        throw new Error("demoEndsAt must be an ISO time with a timezone.");
    }
    const publicAccess = (config.get("publicAccess") ?? "false").trim();
    if (publicAccess !== "true" && publicAccess !== "false") {
        throw new Error("publicAccess must be true or false.");
    }
    const mcpPrincipals = required(config, "mcpPrincipals").split(",").map((email) => email.trim()).filter(Boolean);
    if (mcpPrincipals.length === 0 || !mcpPrincipals.every((email) => /^[^\s@,:]+@[^\s@,:]+\.[^\s@,:]+$/.test(email))) {
        throw new Error("mcpPrincipals must be a comma list of plain email addresses.");
    }
    return {
        clusterName,
        clusterLocation,
        staticIpName,
        domain,
        apiDigest: digest(config, "apiDigest"),
        frontendDigest: digest(config, "frontendDigest"),
        mcpDigest: digest(config, "mcpDigest"),
        workerDigest: digest(config, "workerDigest"),
        jevSecretVersion,
        demoEndsAt,
        publicAccess: publicAccess === "true",
        mcpPrincipals,
    };
}
