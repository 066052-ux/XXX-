from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Zunjie Auto Sales Agent API"
    environment: str = "development"
    database_url: str = "sqlite:///./zunjie_dev.db"
    api_prefix: str = "/api/v1"
    jwt_secret_key: str = "INSECURE-LOCAL-ONLY-CHANGE-ME"
    jwt_issuer: str = "zunjie-sales-api"
    access_token_minutes: int = 30

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
