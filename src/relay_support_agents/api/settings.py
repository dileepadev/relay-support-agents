"""The agent API's own settings (sessions, staff accounts, demo), next to `Settings`."""

from pathlib import Path
from typing import Annotated

from pydantic import Field, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class CodeDelivery:
    """How a one-time code reaches the customer."""

    DEMO = "demo"  # shown in a simulated text message next to the chat, never in the transcript


class ApiSettings(BaseSettings):
    """Read once at startup. `STAFF_ACCOUNTS` maps a username to a scrypt hash
    (`make staff-password`); a username in `STAFF_LEADS` may use the kill switches.
    `DEMO_RESET_DATABASE_URL` (the owner role) turns on the lead's "reset demo" button;
    leave it unset anywhere but a demo database."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", frozen=True
    )

    api_session_key: Annotated[SecretStr, Field(min_length=32)]
    api_session_minutes: Annotated[int, Field(gt=0)] = 60
    staff_accounts: dict[str, str] = {}
    staff_leads: tuple[str, ...] = ()
    staff_login_attempts_per_minute: Annotated[int, Field(gt=0)] = 5  # per username, then 429
    demo_personas: tuple[str, ...] = ("C-101", "C-104", "C-105")
    llm_scripts_dir: Path = Path("config/scripted")
    web_origins: tuple[str, ...] = ()
    code_delivery: str = CodeDelivery.DEMO
    demo_reset_database_url: PostgresDsn | None = None
