from pydantic import model_validator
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

    @model_validator(mode="after")
    def validate_security_settings(self):
        if self.access_token_minutes < 5 or self.access_token_minutes > 120:
            raise ValueError("ACCESS_TOKEN_MINUTES must be between 5 and 120")
        if self.environment.lower() in {"production", "prod"}:
            if self.jwt_secret_key == "INSECURE-LOCAL-ONLY-CHANGE-ME" or len(self.jwt_secret_key) < 32:
                raise ValueError("Production requires a unique JWT_SECRET_KEY of at least 32 characters")
            if self.database_url.startswith("sqlite"):
                raise ValueError("Production must use PostgreSQL, not SQLite")
        return self


settings = Settings()
