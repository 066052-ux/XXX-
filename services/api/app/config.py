from cryptography.fernet import Fernet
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
    wecom_token: str = ""
    wecom_encoding_aes_key: str = ""
    wecom_corp_id: str = ""
    wecom_organization_slug: str = ""
    wecom_event_encryption_key: str = ""
    wecom_contact_secret: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def wecom_enabled(self) -> bool:
        return all([
            self.wecom_token,
            self.wecom_encoding_aes_key,
            self.wecom_corp_id,
            self.wecom_organization_slug,
            self.wecom_event_encryption_key,
        ])

    @property
    def wecom_contact_api_enabled(self) -> bool:
        return self.wecom_enabled and bool(self.wecom_contact_secret)

    @model_validator(mode="after")
    def validate_security_settings(self):
        if self.access_token_minutes < 5 or self.access_token_minutes > 120:
            raise ValueError("ACCESS_TOKEN_MINUTES must be between 5 and 120")
        if self.environment.lower() in {"production", "prod"}:
            if self.jwt_secret_key == "INSECURE-LOCAL-ONLY-CHANGE-ME" or len(self.jwt_secret_key) < 32:
                raise ValueError("Production requires a unique JWT_SECRET_KEY of at least 32 characters")
            if self.database_url.startswith("sqlite"):
                raise ValueError("Production must use PostgreSQL, not SQLite")
        wecom_values = [
            self.wecom_token,
            self.wecom_encoding_aes_key,
            self.wecom_corp_id,
            self.wecom_organization_slug,
            self.wecom_event_encryption_key,
        ]
        if any(wecom_values) and not all(wecom_values):
            raise ValueError(
                "WeCom integration requires token, AES key, corp ID, organization slug and event encryption key"
            )
        if all(wecom_values):
            try:
                Fernet(self.wecom_event_encryption_key.encode("utf-8"))
            except (ValueError, TypeError) as exc:
                raise ValueError("WECOM_EVENT_ENCRYPTION_KEY must be a valid Fernet key") from exc
        return self


settings = Settings()
