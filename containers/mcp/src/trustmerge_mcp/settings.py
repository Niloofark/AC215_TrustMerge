import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    api_url: str = "http://localhost:9000"
    api_key: str | None = None
    app_url: str = "http://localhost:3000"
    http_allowed_hosts: tuple[str, ...] = ()
    http_allowed_origins: tuple[str, ...] = ()


def _http_allowlist(name: str) -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, "").split(",") if value.strip())


def load_settings() -> Settings:
    return Settings(
        api_url=os.getenv("TM_API_URL", "http://localhost:9000").rstrip("/"),
        api_key=os.getenv("TM_API_KEY") or None,
        app_url=os.getenv("TM_APP_URL", "http://localhost:3000").rstrip("/"),
        http_allowed_hosts=_http_allowlist("TM_MCP_ALLOWED_HOSTS"),
        http_allowed_origins=_http_allowlist("TM_MCP_ALLOWED_ORIGINS"),
    )
