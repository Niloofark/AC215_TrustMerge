import ipaddress
import os
from dataclasses import dataclass
from urllib.parse import urlsplit

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@dataclass(frozen=True)
class Settings:
    api_url: str = "http://localhost:9000"
    api_key: str | None = None
    app_url: str = "http://localhost:3000"
    api_cloud_run_audience: str | None = None
    http_allowed_hosts: tuple[str, ...] = ()
    http_allowed_origins: tuple[str, ...] = ()
    mcp_auth: str | None = None
    mcp_audiences: tuple[str, ...] = ()
    mcp_allowed_principals: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.mcp_auth not in (None, "google"):
            raise ValueError("TM_MCP_AUTH must be google or none")
        if self.mcp_auth == "google" and not (self.mcp_audiences and self.mcp_allowed_principals):
            raise ValueError("TM_MCP_AUTH=google needs TM_MCP_AUDIENCES and TM_MCP_ALLOWED_PRINCIPALS")
        if any(
            p.lower().startswith(("user:", "serviceaccount:", "group:")) for p in self.mcp_allowed_principals
        ):
            raise ValueError("TM_MCP_ALLOWED_PRINCIPALS must use bare emails without IAM prefixes")
        if self.mcp_auth != "google" and not all(_is_local_host(host) for host in self.http_allowed_hosts):
            raise ValueError("TM_MCP_ALLOWED_HOSTS names a non-local host, so TM_MCP_AUTH must be google")


def _is_local_host(entry: str) -> bool:
    host = entry.strip().lower()
    if host.startswith("["):
        host = host[1:].partition("]")[0]
    elif host.count(":") == 1:
        host = host.partition(":")[0]
    return host in LOCAL_HOSTS


def is_loopback_bind(host: str) -> bool:
    host = host.strip().strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _comma_list(name: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, "").split(",") if value.strip())


def _mcp_auth() -> str | None:
    value = os.getenv("TM_MCP_AUTH", "").strip().lower()
    return None if value in ("", "none") else value


def load_settings() -> Settings:
    api_url = os.getenv("TM_API_URL", "http://localhost:9000").rstrip("/")
    audience = os.getenv("TM_API_CLOUD_RUN_AUDIENCE", "").rstrip("/") or None
    if audience:
        parsed_api = urlsplit(api_url)
        parsed_audience = urlsplit(audience)
        if (
            parsed_audience.scheme != "https"
            or not parsed_audience.netloc
            or parsed_audience.path
            or parsed_audience.query
            or parsed_audience.fragment
            or parsed_audience.username
            or parsed_audience.password
        ):
            raise ValueError("TM_API_CLOUD_RUN_AUDIENCE must be an HTTPS service origin")
        if (parsed_api.scheme, parsed_api.netloc) != (parsed_audience.scheme, parsed_audience.netloc):
            raise ValueError("TM_API_CLOUD_RUN_AUDIENCE must match the TM_API_URL origin")
    return Settings(
        api_url=api_url,
        api_key=os.getenv("TM_API_KEY") or None,
        app_url=os.getenv("TM_APP_URL", "http://localhost:3000").rstrip("/"),
        api_cloud_run_audience=audience,
        http_allowed_hosts=_comma_list("TM_MCP_ALLOWED_HOSTS"),
        http_allowed_origins=_comma_list("TM_MCP_ALLOWED_ORIGINS"),
        mcp_auth=_mcp_auth(),
        mcp_audiences=_comma_list("TM_MCP_AUDIENCES"),
        mcp_allowed_principals=_comma_list("TM_MCP_ALLOWED_PRINCIPALS"),
    )
