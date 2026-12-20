from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "development"
    database_url: str = "postgresql+psycopg://wonder:wonder-dev-password@localhost:5432/wonder"
    redis_url: str = "redis://localhost:6379/0"
    user_token: str = "demo-user-token"
    device_id: str = "cam_demo_001"
    device_token: str = "demo-device-token"
    storage_backend: str = "local"
    local_media_dir: str = "./var/media"
    public_api_base_url: str = "http://localhost:8000"
    s3_endpoint_url: str | None = None
    s3_region: str = "ap-east-1"
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    media_url_signing_secret: str = "local-only-change-before-deploy"
    upload_url_ttl_seconds: int = 600
    read_url_ttl_seconds: int = 600
    max_media_bytes: int = 15 * 1024 * 1024
    recognizer_provider: str = "mock"
    celery_task_always_eager: bool = False
    demo_preview_enabled: bool = False
    habit_summary_enabled: bool = False
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
