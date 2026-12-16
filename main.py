"""Entry point for scraping Help Center articles and delta-syncing the Gemini Vector Store."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from src.config import Settings
from src.scraper import ZendeskScraper
from src.vector_store import GeminiVectorStoreSync


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "google_genai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Scrape Zendesk articles to clean Markdown and delta-sync Gemini Vector Store."
    )
    parser.add_argument(
        "--max-articles",
        type=int,
        default=None,
        help="Override maximum number of articles to scrape (minimum 30).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only scrape and save clean Markdown locally without calling Gemini API.",
    )
    parser.add_argument(
        "--ask",
        type=str,
        default=None,
        help="Run a grounded sanity-check question against OptiBot after syncing.",
    )
    parser.add_argument(
        "--summary-json",
        type=Path,
        default=None,
        help="Optional file path to write JSON execution artefact/summary.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_logging()
    logger = logging.getLogger("main")
    args = _build_parser().parse_args(argv)

    settings = Settings.from_env()
    max_articles = args.max_articles or settings.max_articles

    logger.info("Starting knowledge-base scrape from %s (target=%d)", settings.zendesk_base_url, max_articles)
    scraper = ZendeskScraper(base_url=settings.zendesk_base_url)
    articles = scraper.scrape_to_markdown(
        output_dir=settings.output_dir,
        max_articles=max_articles,
    )
    logger.info("Normalized %d Markdown files into %s", len(articles), settings.output_dir)

    if args.dry_run:
        logger.info("Dry-run enabled; skipping Vector Store upload.")
        return 0

    if not settings.api_key:
        logger.error("Missing API key. Set GEMINI_API_KEY or API_KEY environment variable.")
        return 1

    syncer = GeminiVectorStoreSync(
        api_key=settings.api_key,
        store_name=settings.vector_store_name,
        store_display_name=settings.store_display_name,
        max_tokens_per_chunk=settings.max_tokens_per_chunk,
        max_overlap_tokens=settings.max_overlap_tokens,
    )
    report = syncer.sync_articles(articles)

    logger.info(
        "Vector Store: %s (display_name=%s)",
        report.store_name,
        report.store_display_name,
    )
    logger.info(
        "Chunking config: max_tokens_per_chunk=%d, max_overlap_tokens=%d",
        report.max_tokens_per_chunk,
        report.max_overlap_tokens,
    )
    logger.info(
        "Embedded this run: %d files, %d chunks (Store total: %d files, %d chunks)",
        report.files_embedded,
        report.chunks_embedded,
        report.total_files_in_store,
        report.total_chunks_in_store,
    )
    logger.info(
        "Delta counts — added: %d, updated: %d, skipped: %d",
        report.added,
        report.updated,
        report.skipped,
    )

    if args.summary_json:
        args.summary_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **asdict(report),
        }
        args.summary_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        logger.info("Wrote run summary artefact to %s", args.summary_json)

    if args.ask:
        logger.info("Querying OptiBot Assistant: %s", args.ask)
        answer = syncer.ask_assistant(args.ask, store_name=report.store_name)
        print("\n=== OptiBot Grounded Reply ===")
        print(answer)
        print("==============================\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
