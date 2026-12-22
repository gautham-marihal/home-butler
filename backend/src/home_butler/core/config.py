from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# --------------------------------------------------
# 1. SETTINGS
# --------------------------------------------------


class Settings(BaseSettings):
    # Read from environment variables or a .env file at the repo root
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_env: str = "development"
    database_url: str = "sqlite:///./data/home_butler.db"
    log_level: str = "INFO"

    # Swiggy Instamart MCP (login also needs the redirect URI and the encryption key)
    swiggy_mcp_url: str = "https://mcp.swiggy.com/im"
    swiggy_oauth_redirect_uri: str | None = None
    token_encryption_key: SecretStr | None = None  # Fernet key for stored Swiggy tokens

    # The agent (OpenAI). The model is the household's choice, so there is no default.
    openai_api_key: SecretStr | None = None
    agent_model: str | None = None


@lru_cache
def get_settings():
    return Settings()
