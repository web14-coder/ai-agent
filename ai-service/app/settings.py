import os
from pathlib import Path

from dotenv import dotenv_values

SERVICE_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = SERVICE_ROOT / ".env"
DEFAULT_DATABASE_PATH = SERVICE_ROOT / "data" / "ledgerly.sqlite"


def setting(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is not None:
        return value
    configured = dotenv_values(ENV_FILE).get(name)
    return configured if configured is not None else default
