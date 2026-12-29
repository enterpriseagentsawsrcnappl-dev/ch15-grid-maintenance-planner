"""Runtime settings, read from environment variables (12-factor)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GRID_", extra="ignore")

    database_url: str | None = None          # None: in-memory store (tests, local demo)
    model_provider: str = "offline"          # "offline" or "bedrock" (planner model)
    bedrock_model_id: str = "anthropic.claude-3-5-haiku-20241022-v1:0"
    aws_region: str = "us-east-1"
    max_retries: int = 2                     # retries of a step that times out, before compensation
    step_timeout_seconds: float = 30.0       # bound given to each step task (Lambda timeout in AWS)


@lru_cache
def get_settings() -> Settings:
    return Settings()
