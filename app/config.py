from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://lightify_user:lightify_password@localhost:5432/lightify_db"
    redis_url: str = "redis://localhost:6379/0"
    github_webhook_secret: str = "my_super_secret"
    github_app_id: str = ""
    github_private_key: str = ""
    github_installation_id: str = ""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

settings = Settings()
