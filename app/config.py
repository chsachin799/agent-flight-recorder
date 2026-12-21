import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "groq").lower()
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_model: str = os.getenv("LLM_MODEL", "llama-3.1-8b-instant")
    db_path: str = os.getenv("DB_PATH", "flight_recorder.db")
    temperature: float = 0.0
    max_steps: int = 6


def get_settings() -> Settings:
    return Settings()
