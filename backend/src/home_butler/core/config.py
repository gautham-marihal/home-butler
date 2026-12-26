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

    # Zepto's MCP server (login also needs the redirect URI and the encryption key)
    zepto_mcp_url: str = "https://mcp.zepto.co.in/mcp"
    zepto_oauth_redirect_uri: str | None = None
    token_encryption_key: SecretStr | None = None  # Fernet key for stored store logins

    # Swiggy Instamart MCP (Pantrio works with Swiggy and Zepto)
    swiggy_mcp_url: str = "https://mcp.swiggy.com/im"
    swiggy_oauth_redirect_uri: str | None = None

    # The agent (OpenAI). The model is the household's choice, so there is no default.
    openai_api_key: SecretStr | None = None
    agent_model: str | None = None
    transcribe_model: str | None = None  # OpenAI model for voice notes; no default either

    # Spoken replies (ElevenLabs text-to-speech). The voice is the household's choice.
    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_voice_id: str | None = None
    elevenlabs_model: str | None = None  # empty: ElevenLabs uses its own default model

    # Dish photos for meal ideas: a photo from Unsplash when one shows the dish, else an
    # AI picture with IMAGE_MODEL (OpenAI, the household's choice: no default), else none.
    unsplash_access_key: SecretStr | None = None
    image_model: str | None = None
    dish_photo_dir: str = "./data/dish_photos"  # where AI pictures are kept

    # Telegram. Only the people in TELEGRAM_ADMIN_IDS (comma separated Telegram user ids)
    # can start a household from the bot; everyone else joins with an invite link.
    telegram_bot_token: SecretStr | None = None
    telegram_admin_ids: str = ""

    # The web app (phase 5). PUBLIC_URL is the HTTPS address the tunnel gives this PC
    # (e.g. from scripts/tunnel.ps1); the bot's "Open Pantrio" button points there.
    public_url: str | None = None
    frontend_dist: str = "../frontend/dist"  # the built web app, served at /app


@lru_cache
def get_settings():
    return Settings()


def admin_ids(settings):
    # "123, 456" -> {123, 456}
    ids = set()
    for part in settings.telegram_admin_ids.split(","):
        if part.strip():
            ids.add(int(part.strip()))
    return ids
