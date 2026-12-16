"""Zendesk Help Center scraper and local Markdown file writer."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from src.markdown_cleaner import (
    compute_content_hash,
    extract_slug_from_url,
    html_to_clean_markdown,
)

logger = logging.getLogger(__name__)

# Foundational OptiSigns Help Center articles (YouTube, Getting Started, Screen Pairing,
# Playlists/Schedules, Split Screen, API & GraphQL with code blocks) guaranteed to be
# included alongside the latest updated articles so core product queries always work.
CORE_SEED_ARTICLE_IDS: tuple[int, ...] = (
    360051014713,    # How to Use YouTube with OptiSigns (required sanity-check topic)
    360060202914,    # How to use YouTube Channel with OptiSigns
    1500002131621,   # How to use YouTube Live with OptiSigns
    360016374813,    # Set Up, Add, or Unpair a Screen
    360016375153,    # Assign content to your screens
    360016247974,    # How to Upload & Manage Your Files/Assets
    360016981853,    # Creating and Using Schedules with OptiSigns
    360026559573,    # How to Create and Use the Split Screen App
    360017964153,    # How to Use Weather Apps in OptiSigns
    360016382473,    # How to Use the Website App and Display URLs on OptiSigns
    4414563863827,   # Get Started with OptiSigns API (GraphQL code blocks)
    4414563797139,   # Generate & Manage an OptiSigns API Key
)


@dataclass(frozen=True)
class ScrapedArticle:
    """Normalized Help Center article ready for disk persistence and vector indexing."""

    article_id: str
    title: str
    slug: str
    html_url: str
    updated_at: str
    markdown: str
    content_hash: str
    file_path: Path


class ZendeskScraper:
    """Fetches articles from a Zendesk Help Center API and normalizes them to Markdown."""

    def __init__(
        self,
        base_url: str = "https://support.optisigns.com",
        locale: str = "en-us",
        timeout: int = 25,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.locale = locale
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "User-Agent": "delta-sync-kb-ingestor/1.0",
            }
        )

    def _get_json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.session.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def fetch_article_by_id(self, article_id: int | str) -> dict[str, Any] | None:
        """Fetch a single Zendesk article payload by ID, returning None if unavailable."""
        url = f"{self.base_url}/api/v2/help_center/{self.locale}/articles/{article_id}.json"
        try:
            payload = self._get_json(url)
            article = payload.get("article")
            if article and not article.get("draft", False) and article.get("body"):
                return article
        except requests.RequestException as exc:
            logger.warning("Skipping seed article %s (%s)", article_id, exc)
        return None

    def fetch_raw_articles(self, max_articles: int = 45) -> list[dict[str, Any]]:
        """Fetch >= 30 valid Help Center articles combining core guides and recent updates."""
        target = max(30, max_articles)
        collected: dict[int, dict[str, Any]] = {}

        # 1. Pull foundational seed articles first
        for seed_id in CORE_SEED_ARTICLE_IDS:
            if len(collected) >= target:
                break
            article = self.fetch_article_by_id(seed_id)
            if article:
                collected[int(article["id"])] = article

        # 2. Fill remaining slots with most recently updated Help Center articles
        # Sorting by `updated_at desc` ensures daily edits/additions across the entire
        # Help Center immediately surface at the top during daily delta runs.
        next_url: str | None = (
            f"{self.base_url}/api/v2/help_center/{self.locale}/articles.json"
        )
        params: dict[str, Any] | None = {
            "per_page": min(100, target),
            "sort_by": "updated_at",
            "sort_order": "desc",
        }

        while next_url and len(collected) < target:
            payload = self._get_json(next_url, params=params)
            params = None  # `next_page` already includes query params
            for article in payload.get("articles", []):
                if article.get("draft", False) or not (article.get("body") or "").strip():
                    continue
                art_id = int(article["id"])
                if art_id not in collected:
                    collected[art_id] = article
                if len(collected) >= target:
                    break
            next_url = payload.get("next_page")

        logger.info("Fetched %d raw articles from %s", len(collected), self.base_url)
        return list(collected.values())

    def scrape_to_markdown(
        self,
        output_dir: Path,
        max_articles: int = 45,
    ) -> list[ScrapedArticle]:
        """Fetch articles, convert to clean Markdown, and save `<slug>.md` files."""
        output_dir.mkdir(parents=True, exist_ok=True)
        raw_articles = self.fetch_raw_articles(max_articles=max_articles)

        used_slugs: set[str] = set()
        results: list[ScrapedArticle] = []

        for raw in raw_articles:
            article_id = str(raw["id"])
            title = (raw.get("title") or f"Article {article_id}").strip()
            html_url = (
                raw.get("html_url")
                or f"{self.base_url}/hc/{self.locale}/articles/{article_id}"
            ).strip()
            updated_at = (raw.get("updated_at") or "").strip()
            body_html = raw.get("body") or ""

            base_slug = extract_slug_from_url(html_url, title, article_id)
            slug = base_slug
            if slug in used_slugs:
                slug = f"{base_slug}-{article_id}"
            used_slugs.add(slug)

            markdown = html_to_clean_markdown(
                body_html,
                title=title,
                article_url=html_url,
            )
            content_hash = compute_content_hash(markdown)

            file_path = output_dir / f"{slug}.md"
            file_path.write_text(markdown, encoding="utf-8")

            results.append(
                ScrapedArticle(
                    article_id=article_id,
                    title=title,
                    slug=slug,
                    html_url=html_url,
                    updated_at=updated_at,
                    markdown=markdown,
                    content_hash=content_hash,
                    file_path=file_path,
                )
            )

        logger.info("Saved %d clean Markdown files to %s", len(results), output_dir)
        return results
