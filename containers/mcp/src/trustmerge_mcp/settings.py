import os
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Settings:
    api_url: str = "http://localhost:9000"
    api_key: str | None = None
    app_url: str = "http://localhost:3000"
    api_cloud_run_audience: str | None = None
    http_allowed_hosts: tuple[str, ...] = ()
    http_allowed_origins: tuple[str, ...] = ()


def _http_allowlist(name: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, "").split(",") if value.strip())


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
        http_allowed_hosts=_http_allowlist("TM_MCP_ALLOWED_HOSTS"),
        http_allowed_origins=_http_allowlist("TM_MCP_ALLOWED_ORIGINS"),
    )
