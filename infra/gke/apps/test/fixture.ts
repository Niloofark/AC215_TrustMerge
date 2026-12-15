// A complete, valid stack config for the tests.
export const valid: Record<string, string> = {
    clusterName: "trustmerge",
    clusterLocation: "us-central1-a",
    staticIpName: "trustmerge-gke",
    domain: "34-1-2-3.sslip.io",
    apiDigest: "a".repeat(64),
    frontendDigest: "b".repeat(64),
    mcpDigest: "c".repeat(64),
    workerDigest: "d".repeat(64),
    jevSecretVersion: "3",
    demoEndsAt: "2027-01-31T23:59:59Z",
    publicAccess: "true",
    mcpPrincipals: "ana@example.com, bo@example.org",
};

export function source(values: Record<string, string>) {
    return { get: (key: string) => values[key] };
}
