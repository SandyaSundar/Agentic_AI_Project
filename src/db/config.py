"""Database configuration and environment loading."""

import os
from functools import lru_cache

from dotenv import load_dotenv


@lru_cache(maxsize=1)
def get_database_url() -> str:
    """Return DATABASE_URL from environment or .env file."""
    load_dotenv()
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            "DATABASE_URL is not set. Copy .env.example to .env and add your PostgreSQL password."
        )
    return database_url
