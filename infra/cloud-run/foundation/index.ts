import * as gcp from "@pulumi/gcp";
import * as pulumi from "@pulumi/pulumi";

const config = new pulumi.Config();
const project = new pulumi.Config("gcp").get("project") ?? "trustmerge";
const region = config.get("region") ?? "us-central1";
const zone = config.get("zone") ?? "us-central1-a";

if (project !== "trustmerge") {
    throw new Error("This production foundation must use the trustmerge project.");
}
if (region !== "us-central1") {
    throw new Error("This production foundation must use us-central1.");
}
if (!/^us-central1-[a-f]$/.test(zone)) {
    throw new Error("Choose a us-central1 zone for Filestore.");
}

const protect = { protect: true };
const apis = [
    "aiplatform",
    "compute",
    "file",
    "redis",
    "run",
    "secretmanager",
].map((api) => new gcp.projects.Service(api, {
    project,
    service: `${api}.googleapis.com`,
    disableOnDestroy: false,
}, protect));

const network = new gcp.compute.Network("trustmerge-production", {
    project,
    name: "trustmerge-production",
    autoCreateSubnetworks: false,
    routingMode: "REGIONAL",
}, { ...protect, dependsOn: apis });

const subnet = new gcp.compute.Subnetwork("trustmerge-production-cloud-run", {
    project,
    name: "trustmerge-production-cloud-run",
    region,
    network: network.id,
    ipCidrRange: "10.76.0.0/24",
    privateIpGoogleAccess: true,
}, protect);

const redis = new gcp.redis.Instance("trustmerge-production", {
    project,
    name: "trustmerge-production",
    region,
    tier: "STANDARD_HA",
    memorySizeGb: 1,
    redisVersion: "REDIS_7_2",
    authEnabled: true,
    transitEncryptionMode: "SERVER_AUTHENTICATION",
    authorizedNetwork: network.id,
    persistenceConfig: {
        persistenceMode: "RDB",
        rdbSnapshotPeriod: "TWELVE_HOURS",
    },
    deletionProtection: true,
}, { ...protect, dependsOn: apis });

const redisUrlSecret = new gcp.secretmanager.Secret("trustmerge-production-redis-url", {
    project,
    secretId: "trustmerge-production-redis-url",
    replication: { auto: {} },
}, { ...protect, dependsOn: apis });

const redisCaSecret = new gcp.secretmanager.Secret("trustmerge-production-redis-ca", {
    project,
    secretId: "trustmerge-production-redis-ca",
    replication: { auto: {} },
}, { ...protect, dependsOn: apis });

const redisUrl = pulumi.secret(pulumi.all([redis.authString, redis.host, redis.port]).apply(
    ([authString, host, port]) => `rediss://default:${encodeURIComponent(authString)}@${host}:${port}/0?ssl_ca_certs=%2Fsecrets%2Fredis-ca%2Fca.pem`,
));
const redisCaBundle = pulumi.secret(redis.serverCaCerts.apply((certificates) =>
    certificates.map((certificate) => certificate.cert).join("\n"),
));

const redisUrlVersion = new gcp.secretmanager.SecretVersion("trustmerge-production-redis-url", {
    secret: redisUrlSecret.id,
    secretData: redisUrl,
    deletionPolicy: "ABANDON",
});
const redisCaVersion = new gcp.secretmanager.SecretVersion("trustmerge-production-redis-ca", {
    secret: redisCaSecret.id,
    secretData: redisCaBundle,
    deletionPolicy: "ABANDON",
});

const fileShare = new gcp.filestore.Instance("trustmerge-production", {
    project,
    name: "trustmerge-production",
    location: zone,
    tier: "ZONAL",
    fileShares: {
        name: "trustmerge",
        capacityGb: 100,
        nfsExportOptions: [{
            ipRanges: [subnet.ipCidrRange],
            accessMode: "READ_WRITE",
            squashMode: "NO_ROOT_SQUASH",
        }],
    },
    networks: [{
        network: network.name,
        modes: ["MODE_IPV4"],
        connectMode: "DIRECT_PEERING",
    }],
    performanceConfig: {
        fixedIops: { maxIops: 2000 },
    },
    deletionProtectionEnabled: true,
}, { ...protect, dependsOn: apis });

export const networkName = network.name;
export const networkId = network.id;
export const subnetName = subnet.name;
export const subnetId = subnet.id;
export const redisAddress = redis.host;
export const redisPort = redis.port;
export const redisUrlSecretName = redisUrlSecret.secretId;
export const redisUrlSecretVersion = redisUrlVersion.version;
export const redisCaSecretName = redisCaSecret.secretId;
export const redisCaSecretVersion = redisCaVersion.version;
export const nfsAddress = fileShare.networks.apply((networks) => networks[0]?.ipAddresses?.[0]);
export const nfsShare = fileShare.fileShares.apply((share) => share.name);
