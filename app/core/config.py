"""Settings, read from environment variables or .env."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    data_dir: Path = ROOT / "data"
    db_path: Path = ROOT / "data" / "nse.duckdb"

    # NSE has no published rate limit; stay polite.
    nse_min_interval_s: float = 1.0

    # Empty means the Claude SDK looks for its own sign-in, such as `ant auth login`.
    anthropic_api_key: str | None = Field(default=None, repr=False)
    llm_model: str = "claude-sonnet-5-6"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"

    live_feed: Literal["replay", "kite"] = "replay"
    kite_api_key: str | None = None
    kite_api_secret: str | None = None

    api_url: str = "http://127.0.0.1:8000"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"


settings = Settings()
