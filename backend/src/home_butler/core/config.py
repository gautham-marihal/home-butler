from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """App settings, read from environment variables or a .env file at the repo root."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_env: str = "development"
    database_url: str = "sqlite:///./data/home_butler.db"
    log_level: str = "INFO"

    # Swiggy Instamart MCP. The endpoint is Swiggy's published one; login needs the other two.
    swiggy_mcp_url: str = "https://mcp.swiggy.com/im"
    swiggy_oauth_redirect_uri: str | None = None
    token_encryption_key: SecretStr | None = None  # Fernet key for stored Swiggy tokens


@lru_cache
def get_settings() -> Settings:
    return Settings()
