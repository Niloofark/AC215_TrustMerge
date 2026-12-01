import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    api_url: str = "http://localhost:9000"
    api_key: str | None = None
    app_url: str = "http://localhost:3000"


def load_settings() -> Settings:
    return Settings(
        api_url=os.getenv("TM_API_URL", "http://localhost:9000").rstrip("/"),
        api_key=os.getenv("TM_API_KEY") or None,
        app_url=os.getenv("TM_APP_URL", "http://localhost:3000").rstrip("/"),
    )
