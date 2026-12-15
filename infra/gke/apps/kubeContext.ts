import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

// The kubeconfig files kubectl would read, in order.
function kubeconfigFiles(env: NodeJS.ProcessEnv): string[] {
    const list = env.KUBECONFIG?.split(path.delimiter).filter(Boolean);
    return list && list.length > 0 ? list : [path.join(os.homedir(), ".kube", "config")];
}

// The first current-context set in the ambient kubeconfig, as kubectl picks it.
export function currentContext(env: NodeJS.ProcessEnv = process.env): string | undefined {
    for (const file of kubeconfigFiles(env)) {
        let text: string;
        try {
            text = fs.readFileSync(file, "utf8");
        } catch {
            continue;
        }
        const match = /^current-context:[ \t]*["']?([^"'\s]+)["']?[ \t]*$/m.exec(text);
        if (match) {
            return match[1];
        }
    }
    return undefined;
}

// Fails unless the ambient context is the gcloud context for this cluster.
export function requireClusterContext(project: string, location: string, cluster: string, env: NodeJS.ProcessEnv = process.env): string {
    const expected = `gke_${project}_${location}_${cluster}`;
    const actual = currentContext(env);
    if (actual !== expected) {
        throw new Error(`The kubeconfig current context is ${actual ?? "unset"}, not ${expected}. Run gcloud container clusters get-credentials ${cluster} --zone ${location} first.`);
    }
    return actual;
}
