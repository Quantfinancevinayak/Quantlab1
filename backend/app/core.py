"""Application settings loaded from environment variables."""

from functools import lru_cache
import os

from dotenv import load_dotenv


load_dotenv()


class Settings:
    def __init__(self) -> None:
        self.database_url = self.sqlalchemy_url(os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:postgres@localhost:5432/quantlab",
        ))
        direct_url = os.getenv("DIRECT_DATABASE_URL", "").strip()
        self.direct_database_url = self.sqlalchemy_url(direct_url) if direct_url else None
        self.data_start_date = os.getenv("DATA_START_DATE", "2010-01-01")
        self.data_admin_token = os.getenv("DATA_ADMIN_TOKEN", "")
        self.upstox_access_token = os.getenv("UPSTOX_ACCESS_TOKEN", "").strip()
        self.cors_origins = [
            origin.strip() for origin in os.getenv(
                "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",") if origin.strip()
        ]

    @staticmethod
    def sqlalchemy_url(url: str) -> str:
        """Use the installed psycopg 3 driver for standard PostgreSQL URLs."""
        if url.startswith("postgres://"):
            return "postgresql+psycopg://" + url.removeprefix("postgres://")
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url.removeprefix("postgresql://")
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
