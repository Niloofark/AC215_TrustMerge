export function verifiedMcpUrl(urls: string[], host: string): string {
    const expected = `https://${host}`;
    if (!urls.some((url) => new URL(url).origin === expected)) {
        throw new Error(`Cloud Run did not publish the configured MCP hostname ${host}.`);
    }
    return `${expected}/mcp`;
}
