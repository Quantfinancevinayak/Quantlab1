"""Application settings loaded from environment variables."""

from functools import lru_cache
import os

from dotenv import load_dotenv


load_dotenv()


class Settings:
    def __init__(self) -> None:
        self.database_url = os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://postgres:postgres@localhost:5432/quantlab",
        )
        self.data_start_date = os.getenv("DATA_START_DATE", "2010-01-01")
        self.cors_origins = [
            origin.strip() for origin in os.getenv(
                "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",") if origin.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
