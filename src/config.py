"""Centralized configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    """Runtime settings for scraping and vector-store synchronization."""

    api_key: str
    vector_store_name: str | None
    store_display_name: str
    zendesk_base_url: str
    max_articles: int
    output_dir: Path
    max_tokens_per_chunk: int = 500
    max_overlap_tokens: int = 80

    @classmethod
    def from_env(cls, env_path: str | Path | None = None) -> Settings:
        if env_path is not None:
            load_dotenv(env_path, override=False)
        else:
            load_dotenv(override=False)

        # Support both GEMINI_API_KEY and generic API_KEY (e.g. `docker run -e API_KEY=...`)
        api_key = (
            os.getenv("GEMINI_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
            or os.getenv("API_KEY")
            or ""
        ).strip()

        vector_store_name = (os.getenv("GEMINI_VECTOR_STORE_NAME") or "").strip() or None
        store_display_name = (
            os.getenv("STORE_DISPLAY_NAME") or "optibot-support-kb"
        ).strip()
        zendesk_base_url = (
            os.getenv("ZENDESK_BASE_URL") or "https://support.optisigns.com"
        ).rstrip("/")
        max_articles = int(os.getenv("MAX_ARTICLES", "45"))
        output_dir = Path(os.getenv("OUTPUT_DIR", "data/articles"))
        max_tokens_per_chunk = int(os.getenv("MAX_TOKENS_PER_CHUNK", "500"))
        max_overlap_tokens = int(os.getenv("MAX_OVERLAP_TOKENS", "80"))

        return cls(
            api_key=api_key,
            vector_store_name=vector_store_name,
            store_display_name=store_display_name,
            zendesk_base_url=zendesk_base_url,
            max_articles=max_articles,
            output_dir=output_dir,
            max_tokens_per_chunk=max_tokens_per_chunk,
            max_overlap_tokens=max_overlap_tokens,
        )
