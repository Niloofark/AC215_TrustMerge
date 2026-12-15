import * as k8s from "@pulumi/kubernetes";
import * as pulumi from "@pulumi/pulumi";
import { createApps, providerArgs } from "./apps";
import { requireClusterContext } from "./kubeContext";
import { readSettings } from "./settings";

const settings = readSettings(new pulumi.Config());
const context = requireClusterContext("trustmerge", settings.clusterLocation, settings.clusterName);
const provider = new k8s.Provider("gke", providerArgs(context));
const apps = createApps(settings, provider);

export const appUrl = apps.appUrl;
export const jobFormUrl = apps.jobFormUrl;
export const mcpUrl = apps.mcpUrl;
export const workerEnvNames = apps.workerEnvNames;
