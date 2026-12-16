"""Unit tests for stateless delta planning, chunk estimation, and env config."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.config import Settings
from src.scraper import ScrapedArticle
from src.vector_store import (
    RemoteDocument,
    _ensure_article_url_lines,
    estimate_chunk_count,
    plan_delta,
)


def _make_article(article_id: str, slug: str, content_hash: str, words: int = 100) -> ScrapedArticle:
    body = " ".join(["token"] * words)
    return ScrapedArticle(
        article_id=article_id,
        title=f"Title {slug}",
        slug=slug,
        html_url=f"https://support.optisigns.com/hc/en-us/articles/{article_id}-{slug}",
        updated_at="2026-12-16T00:00:00Z",
        markdown=body,
        content_hash=content_hash,
        file_path=Path(f"data/articles/{slug}.md"),
    )


def test_plan_delta_detects_added_updated_and_skipped() -> None:
    scraped = [
        _make_article("101", "unchanged-doc", "hash_aaa"),
        _make_article("102", "modified-doc", "hash_bbb_v2"),
        _make_article("103", "brand-new-doc", "hash_ccc"),
    ]
    remote = [
        RemoteDocument(
            resource_name="fileSearchStores/s1/documents/doc101",
            display_name="unchanged-doc.md",
            article_id="101",
            content_hash="hash_aaa",
            updated_at="2026-12-15T00:00:00Z",
            chunk_count=1,
        ),
        RemoteDocument(
            resource_name="fileSearchStores/s1/documents/doc102_old",
            display_name="modified-doc.md",
            article_id="102",
            content_hash="hash_bbb_v1",
            updated_at="2026-12-15T00:00:00Z",
            chunk_count=1,
        ),
    ]

    delta = plan_delta(scraped, remote)
    by_id = {item.article.article_id: item for item in delta}

    assert by_id["101"].action == "skip"
    assert by_id["101"].stale_remote_names == ()

    assert by_id["102"].action == "update"
    assert by_id["102"].stale_remote_names == ("fileSearchStores/s1/documents/doc102_old",)

    assert by_id["103"].action == "add"
    assert by_id["103"].stale_remote_names == ()


def test_plan_delta_deduplicates_multiple_remote_copies() -> None:
    scraped = [_make_article("200", "dup-doc", "hash_same")]
    remote = [
        RemoteDocument("stores/s/documents/d1", "dup-doc.md", "200", "hash_same", "", 1),
        RemoteDocument("stores/s/documents/d2", "dup-doc.md", "200", "hash_same", "", 1),
    ]

    delta = plan_delta(scraped, remote)
    assert len(delta) == 1
    assert delta[0].action == "update"
    assert delta[0].stale_remote_names == ("stores/s/documents/d1", "stores/s/documents/d2")


def test_estimate_chunk_count_scales_with_document_length() -> None:
    short_md = " ".join(["word"] * 120)
    long_md = " ".join(["word"] * 900)  # ~1197 tokens -> 3 overlapping 500-token chunks

    assert estimate_chunk_count(short_md, max_tokens_per_chunk=500, max_overlap_tokens=80) == 1
    assert estimate_chunk_count(long_md, max_tokens_per_chunk=500, max_overlap_tokens=80) == 3


def test_settings_supports_generic_api_key_env_for_docker_run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    empty_env = tmp_path / ".env.empty"
    empty_env.write_text("", encoding="utf-8")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("API_KEY", "docker_passed_key_123")

    settings = Settings.from_env(env_path=empty_env)
    assert settings.api_key == "docker_passed_key_123"


def test_ensure_article_url_lines_normalizes_markdown_citations() -> None:
    raw_reply = (
        "- Go to Files/Assets > Apps > YouTube.\n\n"
        "See [YouTube Guide](https://support.optisigns.com/hc/en-us/articles/360051014713)."
    )
    out = _ensure_article_url_lines(raw_reply)
    assert "Article URL: https://support.optisigns.com/hc/en-us/articles/360051014713" in out
